import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import httpx
from app.business_review.c1 import C1Client
from app.business_review.c1_workflow import run_c1
from app.business_review.service import _has_complete_source_location


class AllRuleReviewTests(unittest.TestCase):
    @staticmethod
    def make_task(documents):
        return SimpleNamespace(id=1, task_code='C1-OFFLINE-1', borrower='Synthetic Borrower',
            drawdown_currency='USD', drawdown_amount=None, documents=documents)

    def test_batch_failure_records_needs_review_and_preserves_original_result(self):
        from app.business_review.c1_rule_review import review_rules
        finding = dict(rule_id='HARD', raw_status='fail', status='fail', why='amount gap')
        with patch('app.business_review.c1_rule_review.decide', side_effect=RuntimeError('private detail')):
            result = review_rules(self.make_task([]), [finding], None)
        self.assertEqual(finding['status'], 'needs_review')
        self.assertEqual(finding['c1_review']['status'], 'needs_review')
        self.assertEqual(finding['rule_result_before_c1']['status'], 'fail')
        self.assertEqual(finding['rule_result_before_c1']['raw_status'], 'fail')
        self.assertEqual(finding['rule_result_before_c1']['why'], 'amount gap')
        self.assertEqual(set(result['items']), {'HARD'})
        self.assertTrue(finding['requires_resolution'])
        self.assertIn('RuntimeError', finding['c1_review']['reason'])
        self.assertNotIn('private detail', str(result))
        self.assertNotIn('private detail', str(finding))
        self.assertGreater(result['request_chars'],0)

    def test_pass_fail_na_and_unresolved_share_one_mock_jev_batch(self):
        findings = [dict(rule_id=rid, rule_name=rid, raw_status=raw, status=status,
            why='rule reason', requires_resolution=status != 'pass', evidence=[['original', 'value', '']])
            for rid, raw, status in [('P','pass','pass'), ('F','fail','fail'), ('N','skip','not_applicable'),
                                    ('W','warn','needs_review')]]
        findings.append(dict(rule_id='OCR_PARSE_QUALITY_REVIEW', tier='parse_quality', raw_status='warn', status='needs_review'))
        requests = []
        def respond(request):
            body = json.loads(request.content)
            requests.append(body)
            return httpx.Response(200, json={'answers': {key: {'noul': .95} for key in body['questions']}})
        client = C1Client('https://jev.test/v1','synthetic','https://llm.test/v1','synthetic',
                         transport=httpx.MockTransport(respond))
        doc = SimpleNamespace(doc_code='DOC', type_code='COMMERCIAL_CONTRACT', fields={'seller':'Original Seller'},
            field_sources={'seller': {'page':1, 'text':'Original Seller'}}, field_verifications=[], pdf_file=None)
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED',True), \
             patch('app.business_review.c1_workflow.C1Client',return_value=client):
            task = self.make_task([doc])
            result = run_c1(task, findings, _has_complete_source_location, review_all=True)
        self.assertEqual(len(requests),2)
        self.assertEqual(set(requests[0]['questions']) | set(requests[1]['questions']), {'P','F','N','W'})
        state = json.loads(requests[0]['state'])
        self.assertEqual(state['documents'][0]['fields']['seller']['value'],'Original Seller')
        self.assertEqual([f['status'] for f in findings[:4]], ['pass'] * 4)
        self.assertEqual([f['rule_result_before_c1']['status'] for f in findings[:4]],
                         ['pass', 'fail', 'not_applicable', 'needs_review'])
        self.assertEqual([f['rule_result_before_c1']['raw_status'] for f in findings[:4]],
                         ['pass', 'fail', 'skip', 'warn'])
        self.assertTrue(findings[1]['hard_rule_difference'])
        self.assertEqual(findings[1]['c1_review']['status'], 'pass')
        self.assertEqual(result['decided_nodes'],4)
        self.assertEqual(result['executed_nodes'],4)
        from app.business_review.service import input_fingerprint
        self.assertEqual(state['task_version'], input_fingerprint(task))
        for finding in findings[:4]:
            self.assertEqual(finding['route'], 'jev')
            self.assertEqual(finding['confidence'], .95)
            self.assertTrue(finding['reason'])
            self.assertEqual(finding['why'], finding['reason'])
            self.assertEqual(finding['rule_result_before_c1']['why'], 'rule reason')
            self.assertFalse(finding['c1_review']['final_approval'])
        self.assertEqual(findings[4]['status'], 'needs_review')
        self.assertNotIn('c1_review', findings[4])
        self.assertIn({'rule_id': 'OCR_PARSE_QUALITY_REVIEW', 'code': 'diagnostic',
                      'reason': '系统解析质量提示，非业务规则'}, result['skipped'])
        self.assertFalse(any(s.get('rule_id') in {'P','F','N','W'} for s in result['skipped']))

