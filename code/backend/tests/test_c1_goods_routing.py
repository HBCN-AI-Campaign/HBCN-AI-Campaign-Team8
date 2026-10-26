"""Synthetic source-bound regression; HTTP is mocked, no OCR/model billing."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.config import settings
from app.database import Base
from app.business_review.c1 import C1Client
from app.business_review.c1_workflow import run_c1
from app.business_review.completion_gate import blocking_reason
from app.business_review.service import (
    _finding, _has_complete_source_location, create_review_run, unresolved_findings,
)
from app.rule_engine.runner import run_all


GOODS = 'SUPPORTING__GOODS_OR_SERVICE'
PURPOSE = 'SUPPORTING__PURPOSE_COVERAGE'
SOURCE = {'page': 1, 'bbox': [10, 10, 80, 25], 'confidence': .99}


def documents():
    rows = [
        ('COMMERCIAL_CONTRACT', {'goods_or_service': 'CR POSMAC 1.5 COIL GS93032 0.80 X 968 X C', 'amount': 100}),
        ('PROFORMA_INVOICE', {'goods_or_service': 'CR POSMAC 1.5 COIL', 'amount': 101}),
        ('WAYBILL', {'goods_or_service': 'CR POSMAC 1.5 COIL'}),
        ('CUSTOMS_DECLARATION', {'goods_or_service': '非合金钢镀锌镁铝卷板'}),
        ('DRAWDOWN_INSTRUCTION', {'purpose': '采购钢材'}),
    ]
    result = []
    for index, (kind, values) in enumerate(rows):
        fields = deepcopy(values)
        fields['_parsing'] = {'fields': {k: {'status': 'accepted', 'final_value': v}
                                         for k, v in values.items()},
                              'document_errors': [], 'unresolved_fields': [], 'unresolved_required': []}
        result.append(SimpleNamespace(doc_code=f'SYNTHETIC-{index}', type_code=kind,
            fields=fields, field_sources={k: deepcopy(SOURCE) for k in values},
            field_verifications=[], pdf_file=None))
    return result


class C1GoodsRoutingTests(unittest.TestCase):
    def setUp(self):
        self.seen_states = []
        self.enabled = patch.object(settings, 'BUSINESS_REVIEW_C1_ENABLED', True)
        self.enabled.start()
        self.addCleanup(self.enabled.stop)

    def findings(self, docs):
        # These fixtures exercise goods and drawdown-purpose only; other C1
        # nodes have their own partial-context regression coverage.
        return [_finding(row) for row in run_all(docs) if row.rule_id not in {
            'DRAWDOWN_VS_FACILITY_LETTER__FACILITY', 'DRAWDOWN_VS_FACILITY_LETTER__PURPOSE',
            'SUPPORTING__GOODS_FOL_PURPOSE'}]

    def client(self, answer):
        def respond(request):
            body = json.loads(request.content)
            if request.url.path.endswith('/systemone'):
                self.seen_states.append(json.loads(body['state']))
                return httpx.Response(200, json={'answers': {key: {'noul': .7} for key in body['questions']}})
            # Deliberate disagreement: Jev true -> DS false -> GLM independent result.
            value = 'no' if body['model'] == 'deepseek-v4.1-flash' else answer
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': json.dumps({'answers': {GOODS: value, PURPOSE: value}})}}]})
        return C1Client('https://jev.test/v1', 'synthetic', 'https://llm.test/v1',
                        'synthetic', transport=httpx.MockTransport(respond))

    def test_multilingual_goods_reach_c1_and_persist_without_clearing_hard_amount_failure(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            task = models.ReviewTask(task_code='SYNTHETIC-C1', borrower='合成客户',
                                    drawdown_currency='CNY', drawdown_amount=100)
            for doc in documents():
                task.documents.append(models.Document(doc_code=doc.doc_code,
                    type_code=models.DocumentType(doc.type_code), fields=doc.fields,
                    field_sources=doc.field_sources))
            db.add(task)
            db.flush()
            before = self.findings(task.documents)
            goods = next(f for f in before if f['rule_id'] == GOODS)
            self.assertEqual((goods['raw_status'], goods['tier']), ('warn', 'semantic_rule'))
            self.assertFalse(goods['automation_blocked'])
            with patch('app.business_review.c1_workflow.C1Client', return_value=self.client('yes')):
                run = create_review_run(db, task)
            db.commit()
            db.expire_all()
            saved = db.get(models.BusinessReviewRun, run.id)
            self.assertEqual(saved.decision_model['status'], 'partial')
            self.assertEqual(len(saved.decision_model['calls']), 15)
            goods = next(f for f in saved.findings if f['rule_id'] == GOODS)
            self.assertEqual(goods['status'], 'pass')
            self.assertEqual(goods['c1']['items'][GOODS]['stage'], 'glm')
            self.assertEqual(len(goods['c1_evidence']), 4)
            self.assertEqual(goods['raw_status'], 'warn')
            amount = next(f for f in saved.findings if f['rule_id'] == 'SUPPORTING__AMOUNT')
            self.assertEqual(amount['status'], 'fail')
            self.assertIsNotNone(blocking_reason(amount))
            self.assertIn(amount, unresolved_findings(saved))

    def test_model_negative_and_unknown_remain_unresolved(self):
        for answer, status in [('no', 'fail'), ('unknown', 'needs_review')]:
            with self.subTest(answer=answer):
                docs = documents()
                fs = self.findings(docs)
                with patch('app.business_review.c1_workflow.C1Client', return_value=self.client(answer)):
                    out = run_c1(SimpleNamespace(documents=docs), fs, _has_complete_source_location)
                f = next(f for f in fs if f['rule_id'] == GOODS)
                self.assertEqual(f['status'], status)
                self.assertTrue(f['requires_resolution'])
                self.assertEqual(len(out['calls']), 6)
                self.assertEqual(out['status'], 'awaiting_review' if answer == 'unknown' else 'completed')
                self.assertEqual(out['unknown_nodes'], 2 * int(answer == 'unknown'))

    def test_invalid_goods_response_preserves_candidates_and_purpose_still_runs(self):
        for broken in (None, {'finish_reason': 'length', 'message': {'content': ''}},
                       {'finish_reason': 'stop', 'message': {'content': '{invalid'}}):
            with self.subTest(response=broken):
                docs = documents()
                for doc in docs[:-1]:
                    value = doc.fields.pop('goods_or_service')
                    doc.fields['_parsing']['fields']['goods_or_service'] = {
                        'status': 'conflict', 'machine': {'suggested_value': value,
                        'source': deepcopy(SOURCE), 'issues': ['CONFLICTING_VALUES']}}
                original = deepcopy([d.fields for d in docs])
                seen = []
                def respond(request):
                    body = json.loads(request.content)
                    seen.append(body['model'])
                    if body['model'] == 'jev-latest':
                        return httpx.Response(200, json={'answers': {
                            key: {'noul': .5} for key in body['questions']}})
                    questions = json.loads(body['messages'][1]['content'])['questions']
                    choice = broken if body['model'] == 'glm-5.3' and GOODS in questions else {
                        'finish_reason': 'stop', 'message': {'content': json.dumps({
                            'answers': {key: 'unknown' for key in questions}})}}
                    return httpx.Response(200, json={'choices': [choice],
                        'usage': {'completion_tokens': 8192 if body['model'] == 'glm-5.3' else 20}})
                client = C1Client('https://jev.test/v1', 'synthetic', 'https://llm.test/v1',
                                 'synthetic', transport=httpx.MockTransport(respond))
                fs = self.findings(docs)
                with patch('app.business_review.c1_workflow.C1Client', return_value=client):
                    result = run_c1(SimpleNamespace(documents=docs), fs, _has_complete_source_location)
                self.assertEqual(result['executed_nodes'], 2)
                self.assertEqual(len(seen), 6)
                self.assertEqual([d.fields for d in docs], original)
                goods = next(f for f in fs if f['rule_id'] == GOODS)
                self.assertIsNone(goods['candidate_reference']['value'])
                self.assertEqual(len(goods['candidate_reference']['evidence']), 4)
                self.assertEqual(goods['c1']['items'][GOODS]['service_error'], 'invalid_response')
                purpose = next(f for f in fs if f['rule_id'] == PURPOSE)
                self.assertNotIn('service_error', purpose['c1']['items'][PURPOSE])
                self.assertEqual(purpose['c1']['items'][PURPOSE]['trace'][-1]['answer_states'][PURPOSE], 'unknown')

    def test_suggestions_enter_same_c1_chain_but_never_replace_verified_facts(self):
        docs = documents()
        for doc in docs[:-1]:
            value = doc.fields['goods_or_service']
            doc.fields['goods_or_service'] = None
            doc.fields['_parsing']['fields']['goods_or_service'] = {
                'status': 'conflict', 'final_value': None, 'machine': {
                    'suggested_value': value, 'source': deepcopy(SOURCE),
                    'issues': ['LOW_OCR_SCORE', 'CONFLICTING_VALUES'], 'selected_candidate_id': 'real-candidate-id',
                    'candidates': [{'normalized_value': value, 'raw_value': value, 'source': deepcopy(SOURCE),
                                    'issues': ['LOW_OCR_SCORE']} ]}}
            doc.fields['_parsing']['unresolved_fields'] = ['goods_or_service']
        originals = deepcopy([doc.fields for doc in docs])
        fs = self.findings(docs)
        self.assertEqual(next(f for f in fs if f['rule_id'] == GOODS)['raw_status'], 'skip')
        with patch('app.business_review.c1_workflow.C1Client', return_value=self.client('yes')):
            out = run_c1(SimpleNamespace(documents=docs), fs, _has_complete_source_location)
        self.assertEqual((out['executed_nodes'], out['provisional_nodes'], len(out['calls'])), (2, 2, 6))
        for rule_id in (GOODS, PURPOSE):
            finding = next(f for f in fs if f['rule_id'] == rule_id)
            self.assertEqual(finding['status'], 'needs_review')
            self.assertTrue(finding['requires_resolution'])
            self.assertIsNotNone(blocking_reason(finding))
            self.assertTrue(finding['candidate_reference']['value'])
            self.assertIn('未核实', finding['candidate_reference']['notice'])
        self.assertEqual([doc.fields for doc in docs], originals)
        self.assertEqual(out['status'], 'awaiting_review')
        state = self.seen_states[0]
        self.assertTrue(state['analysis_only'])
        candidate = state['evidence'][0]
        self.assertEqual(candidate['value_kind'], 'parser_suggestion')
        self.assertEqual(candidate['verification_status'], 'unverified')
        self.assertEqual(candidate['issues'], ['LOW_OCR_SCORE', 'CONFLICTING_VALUES'])
        self.assertEqual(candidate['selected_candidate_id'], 'real-candidate-id')
        self.assertEqual(candidate['source']['bbox'], SOURCE['bbox'])
        self.assertEqual(candidate['candidates'][0]['normalized_value'], originals[0]['_parsing']['fields']['goods_or_service']['machine']['suggested_value'])
        self.assertEqual(candidate['candidates'][0]['issues'], ['LOW_OCR_SCORE'])
        # Exercise the real snapshot service and JSON persistence, including an
        # unknown model answer, rather than only testing the adapter in isolation.
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            task = models.ReviewTask(task_code='SYNTHETIC-SUGGESTED', borrower='合成客户',
                                    drawdown_currency='CNY', drawdown_amount=100)
            for doc in docs:
                task.documents.append(models.Document(doc_code=doc.doc_code,
                    type_code=models.DocumentType(doc.type_code), fields=deepcopy(doc.fields),
                    field_sources=deepcopy(doc.field_sources)))
            db.add(task)
            db.flush()
            with patch('app.business_review.c1_workflow.C1Client', return_value=self.client('unknown')):
                run = create_review_run(db, task)
            db.commit()
            db.expire_all()
            saved = db.get(models.BusinessReviewRun, run.id)
            goods = next(f for f in saved.findings if f['rule_id'] == GOODS)
            self.assertEqual(goods['candidate_reference']['status'], 'unverified')
            self.assertIsNone(goods['candidate_reference']['value'])
            self.assertIn('无法判断', goods['candidate_reference']['why'])
            self.assertEqual(goods['status'], 'needs_review')
            from app.business_review.report import render_business_review_report
            report = render_business_review_report(task, saved, process_report=True)
            self.assertIn('基于未核实建议值的AI初审参考', report)
            self.assertIn('LOW_OCR_SCORE', report)

    def test_truly_missing_node_inputs_explain_gap_without_stopping_other_nodes(self):
        docs = documents()
        for doc in docs[:-1]:
            doc.fields['goods_or_service'] = None
        fs = self.findings(docs)
        with patch('app.business_review.c1_workflow.C1Client', return_value=self.client('unknown')):
            out = run_c1(SimpleNamespace(documents=docs), fs, _has_complete_source_location)
        self.assertEqual(out['executed_nodes'], 2)
        goods = next(f for f in fs if f['rule_id'] == GOODS)
        self.assertIsNone(goods['candidate_reference']['value'])
        self.assertTrue(any('missing_value' in gap['codes'] for gap in goods['candidate_reference']['gaps']))

    def test_unverified_semantic_warn_is_analyzed_without_becoming_pass(self):
        docs = documents()
        docs[0].fields['_parsing']['unresolved_fields'] = ['goods_or_service']
        fs = self.findings(docs)
        goods = next(f for f in fs if f['rule_id'] == GOODS)
        self.assertEqual(goods['raw_status'], 'warn')
        self.assertTrue(goods['automation_blocked'])
        with patch('app.business_review.c1_workflow.C1Client', return_value=self.client('yes')):
            out = run_c1(SimpleNamespace(documents=docs), fs, _has_complete_source_location)
        self.assertEqual(len(out['calls']), 6)
        self.assertEqual(out['provisional_nodes'], 2)
        self.assertEqual(goods['status'], 'needs_review')
        self.assertTrue(goods['automation_blocked'])
        self.assertTrue(goods['c1_analysis_only'])
        self.assertEqual(goods['candidate_reference']['status'], 'unverified')

    def test_current_confirmation_overrides_stale_projection_in_c1_without_rewriting_it(self):
        docs = documents()
        stale = {'goods_or_service': {'status': 'conflict', 'value': None}}
        docs[0].fields['_rule_fields'] = deepcopy(stale)
        docs[0].field_verifications = [SimpleNamespace(id=1, field_key='goods_or_service', status='confirmed')]
        fs = self.findings(docs)
        with patch('app.business_review.c1_workflow.C1Client', return_value=self.client('yes')):
            out = run_c1(SimpleNamespace(documents=docs), fs, _has_complete_source_location)
        self.assertEqual(len(out['calls']), 6)
        self.assertEqual(next(f for f in fs if f['rule_id'] == GOODS)['status'], 'pass')
        self.assertEqual(docs[0].fields['_rule_fields'], stale)

    def test_local_gaps_allow_partial_analysis_with_explicit_unverified_result(self):
        for gap in ('value', 'location', 'projection', 'audit', 'quality'):
            with self.subTest(gap=gap):
                docs = documents()
                # Exercise adapter defenses even if a caller supplies an unblocked WARN.
                fs = [{'finding_id': GOODS, 'rule_id': GOODS, 'raw_status': 'warn',
                       'status': 'needs_review', 'requires_resolution': True}]
                if gap == 'value':
                    docs[0].fields['goods_or_service'] = None
                elif gap == 'location':
                    docs[0].field_sources['goods_or_service'] = {'page': 1}
                elif gap == 'projection':
                    docs[0].fields['_rule_fields'] = {'goods_or_service': {'status': 'conflict', 'value': None}}
                elif gap == 'audit':
                    docs[0].fields['_parsing']['unresolved_fields'] = ['goods_or_service']
                else:
                    fs.append({'finding_id': f'OCR_QUALITY__{docs[0].doc_code}__goods_or_service',
                               'rule_id': 'OCR_PARSE_QUALITY_REVIEW', 'raw_status': 'warn'})
                with patch('app.business_review.c1_workflow.C1Client', return_value=self.client('yes')):
                    out = run_c1(SimpleNamespace(documents=docs), fs, _has_complete_source_location)
                self.assertEqual(len(out['calls']), 3)
                self.assertEqual(out['provisional_nodes'], 1)
                self.assertTrue(fs[0]['candidate_reference']['gaps'])
                self.assertEqual(fs[0]['status'], 'needs_review')

    def test_every_pre_route_exit_is_explained_including_disabled_empty_and_absent_nodes(self):
        findings = [
            {'rule_id': 'HARD_AMOUNT', 'raw_status': 'fail', 'status': 'fail', 'tier': 'strong_rule'},
            {'rule_id': GOODS, 'raw_status': 'pass', 'status': 'pass'},
            {'rule_id': 'DRAWDOWN_VS_FACILITY_LETTER__FACILITY', 'raw_status': 'fail',
             'status': 'fail', 'tier': 'strong_rule'},
        ]
        with patch('app.business_review.c1_workflow.C1Client') as client:
            out = run_c1(SimpleNamespace(documents=[]), findings, _has_complete_source_location)
            self.assertEqual({s['code'] for s in out['skipped']},
                             {'raw_status_not_warn', 'completion_blocked', 'node_not_emitted'})
            self.assertEqual(len(out['skipped']), len(findings) + 3)
            empty = run_c1(SimpleNamespace(documents=[]), [], _has_complete_source_location)
            self.assertIn('no_findings', [s['code'] for s in empty['skipped']])
            self.assertEqual(sum(s['code'] == 'node_not_emitted' for s in empty['skipped']), 5)
            with patch.object(settings, 'BUSINESS_REVIEW_C1_ENABLED', False):
                disabled = run_c1(SimpleNamespace(documents=[]), findings, _has_complete_source_location)
                self.assertEqual(disabled['status'], 'not_configured')
                self.assertTrue(all(s['code'] == 'disabled' for s in disabled['skipped']))
            client.assert_not_called()

    def test_semantic_fail_still_reaches_c1_but_hard_fail_does_not(self):
        docs = documents()
        findings = self.findings(docs)
        goods = next(f for f in findings if f['rule_id'] == GOODS)
        goods['raw_status'] = 'fail'
        goods['status'] = 'fail'
        hard = {'rule_id': 'SUPPORTING__AMOUNT', 'raw_status': 'fail', 'status': 'fail',
                'requires_resolution': True}
        findings.append(hard)
        with patch('app.business_review.c1_workflow.C1Client', return_value=self.client('unknown')):
            out = run_c1(SimpleNamespace(documents=docs), findings, _has_complete_source_location)
        self.assertEqual(len(out['calls']), 6)
        self.assertEqual(goods['status'], 'needs_review')
        self.assertIn('c1', goods)
        self.assertNotIn('c1', hard)
        self.assertIn('completion_blocked', [s['code'] for s in out['skipped']])

    def test_missing_unverified_purpose_does_not_block_four_document_goods_comparison(self):
        docs = documents()
        docs[-1].fields['purpose'] = None
        docs[-1].fields['_parsing']['unresolved_fields'] = ['purpose']
        fs = self.findings(docs)
        with patch('app.business_review.c1_workflow.C1Client', return_value=self.client('yes')):
            out = run_c1(SimpleNamespace(documents=docs), fs, _has_complete_source_location)
        goods = next(f for f in fs if f['rule_id'] == GOODS)
        purpose = next(f for f in fs if f['rule_id'] == PURPOSE)
        self.assertEqual((goods['status'], len(goods['c1_evidence'])), ('pass', 4))
        self.assertIsNotNone(blocking_reason(purpose))
        self.assertTrue(purpose['requires_resolution'])
        self.assertEqual(len(out['calls']), 6)
        self.assertEqual(out['executed_nodes'], 2)
        self.assertNotIn('purpose', [e['field_key'] for e in goods['c1_evidence']])

    def test_matching_goods_does_not_imply_missing_purpose_is_verified(self):
        docs = documents()
        for doc in docs[:-1]:
            doc.fields['goods_or_service'] = 'same product'
            doc.fields['_parsing']['fields']['goods_or_service']['final_value'] = 'same product'
        docs[-1].fields['purpose'] = None
        fs = self.findings(docs)
        self.assertEqual(next(f for f in fs if f['rule_id'] == GOODS)['status'], 'pass')
        self.assertIsNotNone(blocking_reason(next(f for f in fs if f['rule_id'] == PURPOSE)))


if __name__ == '__main__':
    unittest.main()
