"""Capture the normal C1 SDK request; no model, OCR or database calls."""
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.business_review.c1 import C1Client
from app.business_review.c1_rule_review import review_rules
from app.config import Settings, settings


class DemoCommitmentBaselineTests(unittest.TestCase):
    def capture(self, rule_id='R15S01', *, enabled=True, source_error=False):
        # Customer evidence intentionally differs from the reference templates.
        customer = '2. We confirm that: CUSTOMER ORIGINAL ONLY'
        document = SimpleNamespace(id=1, doc_code='DD-01', type_code='DRAWDOWN_INSTRUCTION',
            pdf_file='uploads/synthetic.pdf', field_sources={}, field_verifications=[],
            fields={'commitment': customer, '_parsing': {'source_sha256': 'a' * 64,
                'source_context': {'source_sha256': 'a' * 64, 'pages': [
                    {'page': 3, 'text': customer, 'method': 'stored_ocr'}]}}})
        task = SimpleNamespace(id=1, task_code='BASELINE-OFFLINE', borrower='synthetic',
            drawdown_currency='USD', drawdown_amount='100', documents=[document])
        finding = {'finding_id': rule_id, 'rule_id': rule_id, 'raw_status': 'warn',
            'status': 'needs_review', 'why': 'standard not supplied'}
        captured = []

        def sdk(operation, payload, *, model):
            captured.append(copy.deepcopy(payload))
            return {'items': [{'id': rule_id, 'status': 'needs_review',
                'reason': 'offline transport fixture, not a model decision'}],
                'model_trace': [], 'error': None}

        read_text = Path.read_text

        def read_source(path, *args, **kwargs):
            if source_error and path.name == 'demo_commitment_templates.json':
                raise OSError('offline missing-source fixture')
            return read_text(path, *args, **kwargs)

        with patch.object(settings, 'DEMO_COMMITMENT_BASELINE_ENABLED', enabled), \
             patch('app.business_review.c1.run_business_analysis', side_effect=sdk), \
             patch('app.business_review.adapter.document_path', return_value='synthetic-path'), \
             patch('app.parsing.cache.file_digest', return_value='a' * 64), \
             patch('app.business_review.adapter.document_page_count', return_value=4), \
             patch('app.business_review.c1_evidence._native_original_pages', return_value=([], [])), \
             patch('app.parsing.cache.ResultCache.load_original_text', return_value=None), \
             patch.object(Path, 'read_text', read_source):
            review_rules(task, [finding], C1Client())
        self.assertEqual(len(captured), 1)
        # Transporting a standard must not predetermine a pass.
        self.assertEqual(finding['status'], 'needs_review')
        return captured[0]

    def test_adopted_demo_is_enabled_by_default_and_can_be_disabled(self):
        self.assertTrue(Settings.model_fields['DEMO_COMMITMENT_BASELINE_ENABLED'].default)
        request = self.capture(enabled=False)
        self.assertNotIn('R15-REF-TEST-BLANK', json.dumps(request['items']))

    def test_numbered_and_legacy_rule_receive_full_sources_separate_from_customer(self):
        baseline = json.loads((Path(__file__).resolve().parents[3] /
            'database/material/demo_commitment_templates.json').read_text(encoding='utf-8'))
        self.assertEqual({d['language'] for d in baseline['documents']}, {'zh', 'en'})
        for rid in ('R15S01', 'DRAWDOWN__COMMITMENT_TEXT'):
            with self.subTest(rule=rid):
                request = self.capture(rid)
                question = request['items'][0]['definition']
                self.assertIn('按本申请语言及原文条件比较承诺正文和续页', question)
                self.assertIn('不再逐案索采用批准', question)
                self.assertIn('不表示银行正式版本已核定', question)
                for document in baseline['documents']:
                    self.assertIn(document['source_filename'], question)
                    self.assertIn(document['source_sha256'], question)
                    self.assertEqual(len(document['pages']), 4)
                    for page in document['pages']:
                        self.assertEqual(hashlib.sha256(page['text'].encode()).hexdigest(),
                            page['text_sha256'])
                        self.assertIn(json.dumps(page['text'], ensure_ascii=False), question)
                original = request['authorized_evidence']['documents'][0]
                self.assertEqual(original['fields']['commitment'],
                    '2. We confirm that: CUSTOMER ORIGINAL ONLY')
                self.assertNotIn('R15-REF-TEST-BLANK', json.dumps(original))

    def test_missing_template_preserves_explicit_gap_without_inventing_standard(self):
        request = self.capture(source_error=True)
        question = request['items'][0]['definition']
        self.assertIn('配置正文读取失败', question)
        self.assertNotIn('R15-REF-TEST-BLANK', question)


if __name__ == '__main__':
    unittest.main()
