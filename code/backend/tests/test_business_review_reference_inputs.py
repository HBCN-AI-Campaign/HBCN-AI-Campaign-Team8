"""Current all-rule C1 contracts; synthetic documents and isolated transports only.

The removed SOFT_NODES whitelist/one-call-per-soft-node behavior was not a
business requirement. Verify full findings, original context and diagnostics.
"""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.business_review.c1 import C1Client, Question, decide
from app.business_review.c1_workflow import node_type, run_c1
from app.business_review.verifications import field_decisions
from app.business_review.service import _has_complete_source_location
from tests.test_candidate_comparison import doc


class ReferenceInputsTests(unittest.TestCase):
    def run_review(self, documents, findings):
        captured = []
        def decision(state, questions, client, **kwargs):
            captured.append((json.loads(state), json.loads(kwargs['sdk_state']), [q.id for q in questions]))
            return {'items': {q.id: {'value': None, 'status': 'needs_review',
                'reason': 'Synthetic unresolved original', 'stage': 'sdk', 'route': 'llm_fallback'}
                for q in questions}}
        task = SimpleNamespace(id=1, task_code='SYNTHETIC-REFERENCE', borrower='Synthetic',
            drawdown_currency='USD', drawdown_amount=None, documents=documents)
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED', True), \
             patch('app.business_review.c1_workflow.C1Client'), \
             patch('app.business_review.c1_rule_review.decide', side_effect=decision):
            result = run_c1(task, findings, _has_complete_source_location)
        return result, captured

    def test_all_business_findings_reach_c1_with_unlocated_original_and_diagnostics_stay_separate(self):
        d = doc('C', 'Synthetic candidate', ['RAW_VALUE_NOT_GROUNDED'])
        proof = {'page': 28, 'text': 'Purpose: purchase of raw materials'}
        d.fields['_parsing']['fields']['seller']['machine']['candidates'][0]['evidence'] = [proof]
        findings = [dict(rule_id=rid, raw_status=raw, status=state, why='Synthetic original computation')
            for rid, raw, state in [('HARD_AMOUNT', 'fail', 'fail'), ('SUPPORTING__SELLER', 'warn', 'needs_review'),
                ('SUPPORTING__GOODS_OR_SERVICE', 'pass', 'pass'),
                ('SUPPORTING__PURPOSE_COVERAGE', 'skip', 'not_applicable'),
                ('DRAWDOWN_VS_FACILITY_LETTER__PURPOSE', 'warn', 'needs_review'),
                ('NEW_DYNAMIC_RULE', 'pass', 'pass')]]
        findings.append(dict(rule_id='OCR_PARSE_QUALITY_REVIEW', tier='parse_quality', status='needs_review'))
        expected = {f['rule_id'] for f in findings if f.get('tier') != 'parse_quality'
                    and node_type(f['rule_id']) == 'business_c1'}
        original = copy.deepcopy(d.fields)
        result, captured = self.run_review([d], findings)
        self.assertEqual(set(result['runs'][0]['items']), expected)
        self.assertEqual(result['executed_nodes'], len(expected))
        self.assertEqual({rid for _, _, ids in captured for rid in ids}, expected)
        self.assertEqual({s['rule_id'] for s in result['skipped']}, {'OCR_PARSE_QUALITY_REVIEW'})
        self.assertTrue(all(f.get('rule_result_before_c1', {}).get('why') == 'Synthetic original computation'
                            for f in findings if f['rule_id'] in expected))
        machine = captured[0][1]['documents'][0]['machine_fields']['seller']
        self.assertEqual(machine['candidates'][0]['evidence'], [proof])
        self.assertNotIn('bbox', machine['candidates'][0]['evidence'][0])
        self.assertEqual(d.fields, original)
        self.assertNotIn('c1_review', findings[-1])

    def test_original_excerpts_and_candidate_issues_survive_full_sdk_input(self):
        d = doc('C', 'Unverified normalization', ['RAW_VALUE_NOT_GROUNDED'])
        machine = d.fields['_parsing']['fields']['seller']['machine']
        proof = {'text': 'Original supplier wording', 'page': 1}
        machine['candidates'][0].update(evidence=[proof], visual_state='clear')
        machine['suggested_value'] = 'Unverified normalization'
        original = copy.deepcopy(d.fields)
        _, captured = self.run_review([d], [dict(rule_id='SUPPORTING__SELLER', raw_status='warn', status='needs_review')])
        received = captured[0][1]['documents'][0]['machine_fields']['seller']
        self.assertEqual(received['candidates'][0]['evidence'], [proof])
        self.assertEqual(received['suggested_value'], 'Unverified normalization')
        self.assertEqual(received['candidates'][0]['issues'], ['RAW_VALUE_NOT_GROUNDED'])
        self.assertIsNone(captured[0][1]['documents'][0]['fields']['seller'])
        self.assertEqual(d.fields, original)

    def test_candidate_only_inputs_keep_each_product_scope_without_inventing_locations(self):
        d = doc('C', 'Synthetic scope candidate')
        d.type_code = 'FACILITY_LETTER'
        scopes = [{'page': 28, 'facility': 'loan', 'text': 'goods and fees'},
                  {'page': 34, 'facility': 'discount', 'text': 'drafts only'}]
        d.fields['_parsing']['source_context'] = {'pages': scopes}
        original = copy.deepcopy(d.fields)
        rid = 'DRAWDOWN_VS_FACILITY_LETTER__PURPOSE'
        result, captured = self.run_review([d], [dict(rule_id=rid, raw_status='warn', status='needs_review')])
        self.assertEqual(result['executed_nodes'], 1)
        context = captured[0][1]['documents'][0]['source_context']
        self.assertEqual(context['pages'], scopes)
        self.assertTrue(all('bbox' not in item for item in context['pages']))
        self.assertEqual(d.fields, original)

    def test_unknown_visual_suggestion_remains_context_without_automatic_fact(self):
        d = doc('C', 'Supplier Alpha', ['LOW_OCR_SCORE'])
        audit = d.fields['_parsing']['fields']['seller']
        audit['status'] = 'unknown'
        audit['machine'].update(method='vision', suggested_value='Supplier Alpha')
        original = copy.deepcopy(d.fields)
        decision = field_decisions(d)['seller']
        self.assertEqual(decision['suggested_value'], 'Supplier Alpha')
        self.assertIsNone(decision['working_value'])
        self.assertTrue(decision['analysis_eligible'])
        self.assertIsNone(decision['source'])
        result, captured = self.run_review([d], [dict(rule_id='SUPPORTING__SELLER', raw_status='warn', status='needs_review')])
        self.assertEqual(result['executed_nodes'], 1)
        self.assertTrue(captured[0][1]['documents'][0]['machine_fields']['seller']['candidates'])
        self.assertEqual(d.fields, original)

    def test_missing_ambiguous_and_ungrounded_candidates_are_not_invented_working_values(self):
        d = doc('C', 'Alpha')
        machine = d.fields['_parsing']['fields']['seller']['machine']
        machine['candidates'].append({**machine['candidates'][0], 'normalized_value': 'Beta'})
        self.assertIsNone(field_decisions(d)['seller']['working_value'])
        machine['candidates'] = []
        self.assertIsNone(field_decisions(d)['seller']['working_value'])
        machine.update(suggested_value='Alpha', issues=['RAW_VALUE_NOT_GROUNDED'])
        self.assertIsNone(field_decisions(d)['seller']['working_value'])
        self.assertTrue(field_decisions(d)['seller']['analysis_eligible'])
        with patch('app.business_review.verifications.effective_statuses', return_value={'seller': 'masked_in_source'}):
            self.assertIsNone(field_decisions(d)['seller']['working_value'])
        # An explicit SDK choice is a working value, even with an issue reminder.
        machine.update(value='Alpha', value_origin='ai', verification_status='needs_review')
        self.assertEqual(field_decisions(d)['seller']['working_value'], 'Alpha')
        self.assertEqual(field_decisions(d)['seller']['verification_status'], 'needs_review')

    def test_structured_requests_and_response_contract(self):
        seen = []
        def handle(request):
            seen.append(json.loads(request.content))
            return httpx.Response(400, json={'error': 'synthetic Jev unavailable'})
        client = C1Client('https://jev.test', 'synthetic', 'https://llm.test', 'synthetic',
                          transport=httpx.MockTransport(handle))
        self.addCleanup(client.close)
        context = {'task_id': 1, 'task_version': 'synthetic-v1', 'documents': [],
                   'rules': [{'rule_id': 'q', 'why': 'Synthetic original rule computation'}]}
        response = {'task_id': 1, 'task_version': 'synthetic-v1',
            'items': [{'id': 'q', 'status': 'needs_review', 'confidence': None,
                       'reason': 'Synthetic missing source', 'evidence_refs': [], 'reminder': ['Original required']}],
            'model_trace': [{'provider': 'opencode_sdk'}]}
        with patch('app.business_review.c1.run_business_analysis', return_value=response) as sdk:
            result = decide(json.dumps(context), [Question('q', 'compare')], client)
        sdk.assert_called_once()
        operation, payload = sdk.call_args.args
        self.assertEqual(operation, 'rule_review')
        self.assertEqual((payload['task_id'], payload['task_version']), (1, 'synthetic-v1'))
        self.assertEqual([item['id'] for item in payload['items']], ['q'])
        self.assertEqual(payload['items'][0]['rule_result'], context['rules'][0])
        row = result['items']['q']
        self.assertEqual(row['status'], 'needs_review')
        self.assertIsNone(row['value'])
        self.assertEqual(row['reason'], 'Synthetic missing source')
        self.assertEqual(row['reminder'], ['Original required'])
        self.assertEqual(row['route'], 'llm_fallback')
        self.assertEqual(row['trace'][-1]['provider'], 'opencode_sdk')
        self.assertEqual(len(seen), 1)
