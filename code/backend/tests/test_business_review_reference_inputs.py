"""Synthetic offline regression: no original materials, service or model calls."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.business_review.c1 import C1Client, Question
from app.business_review.verifications import field_decisions
from app.business_review.service import _candidate_comparisons
from app.business_review.c1_workflow import run_c1, semantic_inputs, SOFT_NODES
from app.business_review.service import _has_complete_source_location
from tests.test_candidate_comparison import doc


class ReferenceInputsTests(unittest.TestCase):
    def test_unresolved_nodes_reach_existing_c1_with_partial_unlocated_original(self):
        d = doc('C', 'untrusted', ['RAW_VALUE_NOT_GROUNDED'])
        d.type_code = 'FACILITY_LETTER'
        machine = d.fields['_parsing']['fields'].pop('seller')['machine']
        machine['candidates'][0]['evidence'] = [dict(page=28, text='Purpose: purchase of raw materials')]
        d.fields = {'purpose': None, '_parsing': {'fields': {'purpose': {'machine': machine}}}}
        captured = []
        def decision(state, questions, client):
            captured.append((questions[0].id, json.loads(state)))
            return {'items': {questions[0].id: {'value': None, 'reason': 'unknown', 'stage': 'human'}}}
        findings = [dict(rule_id=rid, raw_status='skip' if index % 2 else 'warn',
            status='needs_review', requires_resolution=True, automation_blocked=True)
            for index, rid in enumerate(SOFT_NODES)]
        findings.extend([dict(rule_id='HARD_AMOUNT', raw_status='fail', status='fail'),
                         dict(rule_id='SUPPORTING__GOODS_OR_SERVICE', raw_status='pass', status='pass'),
                         dict(rule_id='SUPPORTING__PURPOSE_COVERAGE', raw_status='skip', status='not_applicable', applicable=False)])
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.C1Client'), \
             patch('app.business_review.c1_workflow.decide', side_effect=decision):
            result = run_c1(SimpleNamespace(documents=[d]), findings, _has_complete_source_location)
        self.assertEqual(result['executed_nodes'], 5)
        self.assertEqual({rid for rid, _ in captured}, set(SOFT_NODES))
        purpose = next(state for rid, state in captured if rid.endswith('__PURPOSE'))
        self.assertEqual(purpose['evidence'][0]['value'], 'Purpose: purchase of raw materials')
        self.assertNotIn('bbox', purpose['evidence'][0]['source'])
        self.assertTrue(any('missing_document_or_context' in gap['codes'] for gap in purpose['gaps']))
        self.assertEqual(findings[-3]['status'], 'fail')
        self.assertEqual(findings[-2]['status'], 'pass')
        self.assertEqual(findings[-1]['status'], 'not_applicable')
        self.assertNotIn('evidence_incomplete', [s['code'] for s in result['skipped']])

    def test_rejected_normalization_keeps_original_excerpts_for_semantic_reference(self):
        d = doc('C', 'untrusted normalized text', ['RAW_VALUE_NOT_GROUNDED'])
        machine = d.fields['_parsing']['fields']['seller']['machine']
        proof = {'text': 'Original supplier wording', 'page': 1, 'bbox': [.1, .1, .3, .2]}
        machine['candidates'][0].update(evidence=[proof], visual_state='clear')
        machine['suggested_value'] = 'untrusted normalized text'
        machine['issues'] = ['RAW_VALUE_NOT_GROUNDED']
        original = copy.deepcopy(d.fields)
        self.assertFalse(field_decisions(d)['seller']['analysis_eligible'])
        evidence, gaps = semantic_inputs(SimpleNamespace(documents=[d]),
            {'COMMERCIAL_CONTRACT': 'seller'}, _has_complete_source_location, [], {})
        self.assertEqual(evidence[0]['value'], 'Original supplier wording')
        self.assertEqual(evidence[0]['value_kind'], 'candidate_source_reference')
        self.assertEqual(evidence[0]['verification_status'], 'unverified')
        self.assertEqual(evidence[0]['candidates'][0]['visual_state'], 'clear')
        self.assertIn('normalized_value_unresolved', gaps[0]['codes'])
        self.assertEqual(d.fields, original)
        machine['candidates'][0]['evidence'] = []
        evidence, gaps = semantic_inputs(SimpleNamespace(documents=[d]),
            {'COMMERCIAL_CONTRACT': 'seller'}, _has_complete_source_location, [], {})
        self.assertIsNone(evidence[0]['value'])
        self.assertTrue(evidence[0]['candidates'])
        self.assertIn('missing_value', gaps[0]['codes'])

    def test_candidate_only_inputs_execute_ai_and_keep_each_product_scope(self):
        source = {'page': 1, 'bbox': [.1, .1, .3, .3]}
        docs = [SimpleNamespace(type_code=kind, doc_code=kind, pdf_file=None,
            field_sources={}, fields={'_parsing': {'fields': {
                key: {'status': 'unknown', 'machine': {'candidates': [{
                    'normalized_value': value, 'source': source, 'issues': ['LOW_OCR_SCORE']}]}}
                for key, value in vals.items()}}}) for kind, vals in [
                ('FACILITY_LETTER', {'purpose': 'working capital'}),
                ('DRAWDOWN_INSTRUCTION', {'purpose': 'goods', 'facility': 'loan'})]]
        scopes = [dict(scope_id=str(page), doc_code='FACILITY_LETTER', field_key='facility_terms',
            facility_name=product, clause_heading='Purpose', clause_text=text,
            scope={'pages': [page]}, verification_status='unverified', issues=[],
            cells={'clause_text': {'sources': [{**source, 'page': page, 'text': text}]}})
            for page, product, text in [(28, 'loan', 'goods and fees'), (34, 'discount', 'drafts only')]]
        rid = 'DRAWDOWN_VS_FACILITY_LETTER__PURPOSE'
        finding = dict(rule_id=rid, raw_status='warn', status='needs_review', requires_resolution=True)
        original = copy.deepcopy([d.fields for d in docs])
        captured = []
        def decide(state, questions, client, **kwargs):
            captured.append(json.loads(state))
            return {'items': {rid: {'value': None, 'reason': 'unknown', 'stage': 'human'}}}
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.facility_scopes', return_value=scopes), \
             patch('app.business_review.c1_workflow.C1Client'), \
             patch('app.business_review.c1_workflow.decide', side_effect=decide):
            result = run_c1(SimpleNamespace(documents=docs), [finding], _has_complete_source_location)
        self.assertEqual(result['executed_nodes'], 1)
        self.assertEqual(captured[0]['facility_scopes'], scopes)
        self.assertEqual(captured[0]['scope_request'][0]['value'], 'loan')
        refs = [e for e in captured[0]['evidence'] if e.get('scope_id')]
        self.assertEqual({e['scope_id'] for e in refs}, {'28', '34'})
        self.assertTrue(all('value' not in e for e in refs))
        self.assertEqual(finding['candidate_reference']['value_origin'], 'ai')
        self.assertIsNone(finding['candidate_reference']['value'])
        self.assertEqual([d.fields for d in docs], original)

    def test_unknown_visual_suggestion_stays_usable_without_promoting_fact(self):
        d = doc('C', 'Supplier Alpha', ['LOW_OCR_SCORE'])
        d.fields['seller'] = ''
        audit = d.fields['_parsing']['fields']['seller']
        audit['status'] = 'unknown'
        audit['machine']['candidates'][0]['method'] = 'vision'
        original = copy.deepcopy(d.fields)
        decision = field_decisions(d)['seller']
        self.assertEqual(decision['suggested_value'], 'Supplier Alpha')
        self.assertIsNone(decision['effective_value'])
        self.assertEqual(decision['verification_status'], 'unknown')
        self.assertEqual(decision['value_origin'], 'ai')
        self.assertTrue(decision['analysis_eligible'])
        self.assertEqual(decision['source']['page'], 1)
        finding = dict(rule_id='SUPPORTING__SELLER', status='needs_review', requires_resolution=True)
        _candidate_comparisons(SimpleNamespace(documents=[d, doc('I', 'Supplier Beta')]), [finding])
        ref = finding['candidate_reference']
        self.assertFalse(ref['value'])
        self.assertEqual(ref['value_origin'], 'code')
        self.assertEqual(finding['status'], 'needs_review')
        self.assertEqual(d.fields, original)

    def test_missing_ambiguous_ungrounded_and_terminal_are_not_invented(self):
        d = doc('C', 'Alpha')
        machine = d.fields['_parsing']['fields']['seller']['machine']
        machine['candidates'].append({**machine['candidates'][0], 'normalized_value': 'Beta'})
        self.assertFalse(field_decisions(d)['seller']['analysis_eligible'])
        machine['candidates'] = []
        self.assertFalse(field_decisions(d)['seller']['analysis_eligible'])
        machine.update(suggested_value='Alpha', issues=['RAW_VALUE_NOT_GROUNDED'])
        self.assertFalse(field_decisions(d)['seller']['analysis_eligible'])
        machine['issues'] = []
        with patch('app.business_review.verifications.effective_statuses', return_value={'seller': 'masked_in_source'}):
            self.assertFalse(field_decisions(d)['seller']['analysis_eligible'])

    def test_structured_requests_and_response_contract(self):
        seen = []
        response_body = {'answers': {'q': 'unknown'}}
        def handle(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': json.dumps(response_body)}}]})
        client = C1Client('https://jev.test', 'synthetic', 'https://llm.test', 'synthetic',
                          transport=httpx.MockTransport(handle))
        self.addCleanup(client.close)
        for model in ('deepseek-v4.1-flash', 'glm-5.3'):
            value, trace = client.llm(model, 'synthetic', [Question('q', 'compare')])
            self.assertIsNone(value['q'])
            self.assertIsNone(trace['error'])
            self.assertEqual(trace['response_format'], {'type': 'json_object'})
        self.assertFalse(seen[0]['enable_thinking'])
        self.assertEqual(seen[0]['max_tokens'], 2048)
        self.assertEqual((seen[1]['reasoning_effort'], seen[1]['max_tokens']), ('low', 8192))
        self.assertTrue(seen[1]['enable_thinking'])
        self.assertEqual(len(seen), 2)
