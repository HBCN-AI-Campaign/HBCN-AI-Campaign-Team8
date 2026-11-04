"""Synthetic goods/source regression for the shared SDK; no model or OCR billing."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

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
        enabled = patch.object(settings, 'BUSINESS_REVIEW_C1_ENABLED', True)
        enabled.start()
        self.addCleanup(enabled.stop)

    def case(self, docs):
        return SimpleNamespace(id=1, task_code='SYNTHETIC-GOODS', borrower='fixture',
            drawdown_currency='CNY', drawdown_amount='100', documents=docs)

    def findings(self):
        return [{'finding_id': key, 'rule_id': key, 'raw_status': raw,
                 'status': 'needs_review' if raw == 'warn' else raw, 'why': 'original calculation'}
                for key, raw in [(GOODS, 'warn'), (PURPOSE, 'warn'), ('SUPPORTING__AMOUNT', 'fail')]]

    def run_review(self, docs, findings, states=None, capture=None):
        states = states or {}
        def sdk(operation, payload, *, model):
            self.assertEqual(model, 'deepseek-v4.1-flash')
            if capture is not None:
                capture.append(deepcopy(payload))
            items = []
            for item in payload['items']:
                status = states.get(item['id'], 'needs_review')
                proof = [{'doc_code': docs[0].doc_code, 'page': 1, 'text': 'Synthetic goods source'}]
                definition = item['rule_result'].get('source_definition') or {}
                items.append({'id': item['id'], 'status': status, 'reason': 'Synthetic semantic result',
                    'review_issue': 'missing_evidence' if status == 'needs_review' else None,
                    'evidence_refs': proof, 'subrule_results': [
                        {'seq': sub['seq'], 'status': status, 'reason': 'Synthetic subrule result',
                         'evidence_refs': proof} for sub in definition.get('sub_rules', [])]})
            return {'items': items}
        docs[0].field_sources['goods_or_service']['text'] = 'Synthetic goods source'
        with patch('app.business_review.c1.run_business_analysis', side_effect=sdk) as calls:
            result = run_c1(self.case(docs), findings, _has_complete_source_location)
        return result, calls

    def test_multilingual_goods_and_full_source_documents_reach_same_sdk(self):
        docs = documents()
        findings = self.findings()
        captured = []
        result, calls = self.run_review(docs, findings, {GOODS: 'pass', 'SUPPORTING__AMOUNT': 'fail'}, captured)
        received = {doc['type_code']: doc for doc in captured[0]['authorized_evidence']['documents']}
        self.assertEqual(received['CUSTOMS_DECLARATION']['fields']['goods_or_service'],
                         docs[3].fields['goods_or_service'])
        self.assertEqual(set(received), {d.type_code for d in docs})
        self.assertEqual(findings[0]['status'], 'pass')
        self.assertEqual(findings[2]['status'], 'fail')
        self.assertTrue(findings[2]['requires_resolution'])
        self.assertEqual(result['executed_nodes'], 3)
        self.assertTrue(all(call.kwargs['model'] == 'deepseek-v4.1-flash' for call in calls.call_args_list))

    def test_negative_and_unknown_remain_independent_unresolved_findings(self):
        for state in ['fail', 'needs_review']:
            with self.subTest(state=state):
                findings = self.findings()
                self.run_review(documents(), findings, {GOODS: state})
                self.assertEqual(findings[0]['status'], state)
                self.assertTrue(findings[0]['requires_resolution'])
                self.assertEqual(findings[1]['status'], 'needs_review')

    def test_candidates_conflicts_and_current_projection_are_not_rewritten(self):
        docs = documents()
        docs[0].fields['_rule_fields'] = {'goods_or_service': {'status': 'conflict', 'value': None}}
        docs[0].fields['_parsing']['fields']['goods_or_service']['machine'] = {
            'suggested_value': 'Synthetic goods candidate', 'issues': ['CONFLICTING_VALUES'],
            'candidates': [{'normalized_value': 'Synthetic goods candidate', 'source': deepcopy(SOURCE)}]}
        original = deepcopy([d.fields for d in docs])
        captured = []
        self.run_review(docs, self.findings(), capture=captured)
        self.assertEqual([d.fields for d in docs], original)
        self.assertEqual(captured[0]['authorized_evidence']['documents'][0]['_rule_fields'], docs[0].fields['_rule_fields'])
        self.assertEqual(captured[0]['authorized_evidence']['documents'][0]['machine_fields']['goods_or_service']['candidates'],
                         docs[0].fields['_parsing']['fields']['goods_or_service']['machine']['candidates'])

    def test_missing_purpose_does_not_stop_independent_goods_result(self):
        docs = documents()
        docs[-1].fields['purpose'] = None
        findings = self.findings()
        _, calls = self.run_review(docs, findings, {GOODS: 'pass'})
        self.assertEqual(findings[0]['status'], 'pass')
        self.assertEqual(findings[1]['status'], 'needs_review')
        self.assertTrue(all(call.kwargs['model'] != 'glm-5.3' for call in calls.call_args_list))

    def test_all_raw_states_including_hard_fail_reach_ai_with_original_results(self):
        findings = self.findings()
        findings[0].update(raw_status='pass', status='pass')
        captured = []
        self.run_review(documents(), findings, capture=captured)
        self.assertEqual({i['id'] for p in captured for i in p['items']}, {f['finding_id'] for f in findings})
        self.assertEqual(findings[2]['rule_result_before_c1']['raw_status'], 'fail')
        self.assertTrue(findings[2]['hard_rule_difference'])

    def test_parse_quality_diagnostic_stays_visible_outside_business_model(self):
        findings = self.findings()
        findings.append({'finding_id': 'OCR_PARSE_QUALITY_REVIEW', 'rule_id': 'OCR_PARSE_QUALITY_REVIEW', 'tier': 'parse_quality',
                         'raw_status': 'warn', 'status': 'needs_review'})
        result, _ = self.run_review(documents(), findings)
        self.assertEqual(result['executed_nodes'], 3)
        self.assertNotIn('c1', findings[-1])
        self.assertEqual(findings[-1]['status'], 'needs_review')
        self.assertTrue(any(row['code'] == 'diagnostic' for row in result['skipped']))

    def test_disabled_and_empty_cases_do_not_call_sdk(self):
        with patch('app.business_review.c1.run_business_analysis') as sdk:
            with patch.object(settings, 'BUSINESS_REVIEW_C1_ENABLED', False):
                disabled = run_c1(self.case(documents()), self.findings(), _has_complete_source_location)
            self.assertEqual(disabled['status'], 'not_configured')
            empty = run_c1(self.case(documents()), [], _has_complete_source_location)
        self.assertEqual(empty['executed_nodes'], 0)
        sdk.assert_not_called()


if __name__ == '__main__':
    unittest.main()
