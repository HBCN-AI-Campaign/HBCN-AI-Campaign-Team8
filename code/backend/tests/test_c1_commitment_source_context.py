"""Offline source transport tests; no OCR, model or database calls."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.business_review.c1 import C1Client, Question, review_payload
from app.business_review.c1_rule_review import review_rules

RID = 'DRAWDOWN__COMMITMENT_TEXT'


class CommitmentSourceContextTests(unittest.TestCase):
    def source_context(self):
        from app.parsing.original_text_context import original_text_context
        return original_text_context('a' * 64, [
            {'page': 3, 'text': '2. We confirm that:\nThe requested loan is used for working capital.',
             'method': 'stored_ocr'},
            {'page': 4, 'text': 'Continuation of confirmation.', 'method': 'stored_ocr'}], 4)

    def test_current_receipt_source_reaches_actual_sdk_with_missing_fixed_field(self):
        source = self.source_context()
        document = SimpleNamespace(doc_code='DD-01', type_code='DRAWDOWN_INSTRUCTION',
            pdf_file='uploads/synthetic.pdf', field_sources={}, field_verifications=[], fields={
                'commitment': None, '_parsing': {'run_id': 'synthetic-run',
                    'source_sha256': 'a' * 64, 'source_context': source},
                '_parsing_current': {'source_context': source, 'fields': {
                    'commitment': {'status': 'missing', 'machine': {
                        'value': None, 'issues': ['RULE_FIELD_NOT_INSTANTIATED']}}}},
                '_rule_fields': {'commitment': {'value': None, 'status': 'missing'}}})
        case = SimpleNamespace(id=1, task_code='COMMITMENT-OFFLINE', borrower='synthetic',
            drawdown_currency='CNY', drawdown_amount='100', documents=[document])
        original = copy.deepcopy(document.fields)
        findings = [{'finding_id': RID, 'rule_id': RID, 'raw_status': 'warn', 'status': 'needs_review',
                     'why': '标准全文未提供', 'automation_blocked': False}]
        captured = []

        def sdk(operation, payload, *, model):
            captured.append(copy.deepcopy(payload))
            # Transport fixture, not evidence of a real model decision.
            return {'items': [{'id': RID, 'status': 'needs_review',
                'reason': 'synthetic fixture: standard text is not supplied',
                'reminder': ['standard missing']}], 'model_trace': [], 'error': None}

        client = C1Client()

        with patch('app.business_review.c1.run_business_analysis', side_effect=sdk), \
             patch('app.business_review.adapter.document_path', return_value='synthetic-path'), \
             patch('app.parsing.cache.file_digest', return_value='a' * 64), \
             patch('app.business_review.adapter.document_page_count', return_value=4), \
             patch('app.business_review.c1_evidence._native_original_pages', return_value=([], [])), \
             patch('app.parsing.cache.ResultCache.load_original_text', return_value=None):
            review_rules(case, findings, client)
        self.assertEqual(len(captured), 1)
        received = captured[0]['authorized_evidence']['documents'][0]
        self.assertEqual(captured[0]['visible_document_codes'], ['DD-01'])
        self.assertNotIn('documents', captured[0])
        self.assertEqual(received['source_context']['pages'], source['pages'])
        self.assertEqual(received['source_context']['coverage'], 'partial')
        self.assertEqual(received['source_context']['missing_pages'], [1, 2])
        self.assertIsNone(received['fields']['commitment'])
        self.assertEqual(document.fields, original)
        self.assertEqual(findings[0]['status'], 'needs_review')
        proposition = json.dumps(captured[0]['items'], ensure_ascii=False)
        self.assertIn('规范键为commitment', proposition)
        self.assertIn('缺标准时如实needs_review', proposition)
        self.assertNotIn('STANDARD_COMMITMENT_TEXT', received['source_context'])

    def test_commitment_batch_keeps_context_without_matching_field_keys(self):
        source = self.source_context()
        base = {'documents': [
            {'doc_code': 'OTHER', 'type_code': 'COMMERCIAL_CONTRACT', 'fields': {'amount': '1'}},
            {'doc_code': 'DD-01', 'type_code': 'DRAWDOWN_INSTRUCTION', 'fields': {},
             'source_context': source}]}
        state = review_payload(base, [(Question(RID, 'fixture'), {'finding_id': RID, 'rule_id': RID, 'amount': '1'})], 'deepseek')
        received = next(d for d in state['documents'] if d['doc_code'] == 'DD-01')
        self.assertEqual(received['source_context'], source)
        self.assertEqual(received['fields'], {})

    def test_missing_source_context_does_not_generate_original_text(self):
        base = {'documents': [{'doc_code': 'DD-01', 'type_code': 'DRAWDOWN_INSTRUCTION',
                              'fields': {'commitment': None}}]}
        state = review_payload(base, [(Question(RID, 'fixture'), {'finding_id': RID, 'rule_id': RID})], 'deepseek')
        self.assertNotIn('source_context', state['documents'][0])
        self.assertIsNone(state['documents'][0]['fields']['commitment'])


if __name__ == '__main__':
    unittest.main()
