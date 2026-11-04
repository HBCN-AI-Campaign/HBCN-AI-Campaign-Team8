"""Offline regressions: evidence/SDK decisions survive parsing and projection.

Injected runners/providers are synthetic contracts, not real model acceptance.
"""
from copy import deepcopy
import json
import unittest

import httpx

from app.parsing.config import ParserSettings
from app.parsing.contracts import Page
from app.parsing.pipeline import refresh_parse_result, resolve_parse_fields
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.registry import FIELDS


class SemanticOwnershipTests(unittest.TestCase):
    def test_visual_model_decision_preserves_status_and_requires_current_source(self):
        for state in ('verified', 'needs_review'):
            for matching_source in (True, False):
                with self.subTest(state=state, matching_source=matching_source):
                    item=dict(id='DOC1:interest_rate',value='5年期LPR + 1%',value_origin='ai',
                        verification_status=state,confidence=None,reason='原图所选组合',
                        reminder='标记不清' if state=='needs_review' else '',evidence_refs=[])
                    field=dict(key='interest_rate',value=None,candidates=[],
                        selective_visual=dict(status='completed',input_sha256='current-image'),
                        visual_field_resolution=dict(input_sha256='current-image',
                            source_sha256='source' if matching_source else 'other',item=item))
                    calls=[]
                    def run(_, payload):
                        calls.append(payload)
                        return dict(items=[{**item,'id':task['id'],'value':'文本回退'}
                            for task in payload['items']],model_trace=[])
                    output=resolve_parse_fields(dict(documents=[dict(doc_code='DOC1',
                        type_code='DRAWDOWN_INSTRUCTION',source_sha256='source',fields=[field])]),run)
                    result=output['documents'][0]['fields'][0]
                    requested=[item['id'] for call in calls for item in call['items']]
                    self.assertEqual('DOC1:interest_rate' in requested,not matching_source)
                    self.assertEqual(result['value'],item['value'] if matching_source else '文本回退')
                    self.assertEqual(result['verification_status'],state)

    def resolved(self, kind, values, evidence=None):
        evidence = evidence or ''
        original = {'documents': [{'doc_code': 'DOC1', 'type_code': kind,
            'fields': [{'key': key, 'value': None, 'suggested_value': None,
                'status': 'needs_review', 'candidates': [{'raw_value': evidence,
                    'evidence': [{'page': 1, 'text': evidence, 'method': 'textin_sdk'}]}]}
                for key in values]}]}
        before = deepcopy(original)
        captured = []
        def run(operation, payload):
            self.assertEqual(operation, 'field_resolution')
            captured.append(payload)
            return {'items': [dict(id=item['id'], value=values.get(item['definition']['key']),
                value_origin='ai', verification_status='needs_review', confidence=None,
                reason='依据本件图像及条款，仍有具体疑点', reminder='保留疑点',
                evidence_refs=[{'doc_code': 'DOC1', 'page': 1, 'text': evidence}])
                for item in payload['items']], 'model_trace': []}
        output = resolve_parse_fields(original, run)
        self.assertEqual(original, before)
        self.assertEqual(output['field_resolution']['errors'], [])
        # Offline cache refresh must not reapply case-specific decisions either.
        refreshed = refresh_parse_result(output)
        self.assertEqual(len(captured), 1)
        for result in (output, refreshed):
            fields = {f['key']: f for f in result['documents'][0]['fields']}
            for key, value in values.items():
                self.assertEqual(fields[key]['value'], value)
                self.assertEqual(fields[key]['verification_status'], 'needs_review')
                if key in result['documents'][0]['rule_fields']:
                    self.assertEqual(result['documents'][0]['rule_fields'][key]['value'], value)
        return captured[0], output

    def test_date_null_and_ocr_words_are_not_rewritten_after_sdk(self):
        self.resolved('PAYMENT_INSTRUCTION', {
            'amount': '3.00', 'amount_in_words': 'tnree Renminbi Yuan',
            'debit_date': '2026-10-12', 'payment_date': None,
        }, 'tnree Renminbi Yuan; Debit Date 2026-10-12')

    def test_rate_uses_sdk_selection_not_bare_ocr_digit_or_fixed_option(self):
        for selected in ('5年期LPR 减年利率3%', '固定利率2%'):
            with self.subTest(selected=selected):
                self.resolved('DRAWDOWN_INSTRUCTION', {'interest_rate': selected},
                    '按以下第（i）项计算; LPR期限品种1[5]年; 另减年利率3%')

    def test_uncertain_rate_remains_null_with_complete_candidate_evidence(self):
        payload, _ = self.resolved('DRAWDOWN_INSTRUCTION', {'interest_rate': None},
                                  '第（iii）项 LPR期限品种1[5]年')
        self.assertIn('1[5]年', payload['documents'][0]['fields'][0]['candidates'][0]['raw_value'])
        self.assertIn('never from missing OCR brackets', payload['field_evidence_instruction'])

    def test_facility_identity_and_short_allocation_table_survive_sdk(self):
        self.resolved('FACILITY_LETTER', {
            'borrower': 'EXAMPLE CO., LT',
            'facility': '(1) Import Loan; (2) Working Capital Loan',
            'borrower_allocations': [{'facility_name': 'Import Loan',
                'borrower_name': 'EXAMPLE CO., LT', 'amount': '100.00', 'currency': 'USD'}],
        }, 'Borrower: (1) EXAMPLE CO., LT; Facility/Amount: Combined Facilities')

    def test_human_value_is_not_sent_for_sdk_resolution(self):
        original = {'documents': [{'doc_code': 'DOC1', 'type_code': 'DRAWDOWN_INSTRUCTION',
            'fields': [{'key': 'interest_rate', 'value': '人工更正值', 'value_origin': 'human'}]}]}
        def run(_, payload):
            self.assertNotIn('DOC1:interest_rate', [item['id'] for item in payload['items']])
            return {'items': [], 'model_trace': []}
        output = resolve_parse_fields(original, run)
        self.assertEqual(output['documents'][0]['fields'][0]['value'], '人工更正值')

    def test_actual_visual_request_contains_image_and_general_field_questions(self):
        requests = []
        def handle(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={'choices': [{'finish_reason': 'stop',
                'message': {'content': '{"fields":[]}'}}]})
        cfg = ParserSettings(_env_file=None, vision_base_url='https://example.test/v1',
            vision_api_key='offline', vision_model='qwen3.8-flash', vision_image_enabled=True)
        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            provider = OpenAICompatibleVisionProvider(cfg, client=client)
            provider.extract([Page(1, 10, 10, b'synthetic-image', [])],
                             'DRAWDOWN_INSTRUCTION', FIELDS['DRAWDOWN_INSTRUCTION'], visual=True)
        self.assertEqual(requests[0]['model'], 'qwen3.8-flash')
        content = requests[0]['messages'][1]['content']
        self.assertTrue(any(item['type'] == 'image_url' for item in content))
        sent = json.loads(content[0]['text'])
        rate = next(field for field in sent['fields'] if field['key'] == 'interest_rate')
        spec = next(field for field in FIELDS['DRAWDOWN_INSTRUCTION'] if field['key'] == 'interest_rate')
        self.assertEqual(rate['note'], spec['note'])
        self.assertIn('单选、多选或组合选择', rate['note'])
        self.assertIn('印刷斜线/括号与手写标记', rate['note'])
        self.assertIn('不负责获取基准报价或决定最终执行利率', rate['note'])
        self.assertNotIn('独立确认', rate['note'])
        self.assertNotIn('不得固定认为第iii项是LPR', rate['note'])


if __name__ == '__main__':
    unittest.main()
