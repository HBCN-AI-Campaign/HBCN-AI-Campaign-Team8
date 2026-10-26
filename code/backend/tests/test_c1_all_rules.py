import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import httpx
from app.business_review.c1 import C1Client
from app.business_review.c1_workflow import run_c1
from app.business_review.service import _has_complete_source_location


class AllRuleReviewTests(unittest.TestCase):
    def test_batch_failure_keeps_results_and_records_unknown(self):
        from app.business_review.c1_rule_review import review_rules
        finding = dict(rule_id='HARD', raw_status='fail', status='fail', why='amount gap')
        with patch('app.business_review.c1_rule_review.decide', side_effect=RuntimeError('private detail')):
            result = review_rules(SimpleNamespace(documents=[]), [finding], None)
        self.assertEqual(finding['status'], 'fail')
        self.assertEqual(finding['c1_review']['status'], 'unknown')
        self.assertIn('RuntimeError', finding['c1_review']['reason'])
        self.assertNotIn('private detail', str(result))
        self.assertGreater(result['request_chars'],0)

    def test_pass_fail_na_and_unresolved_share_one_real_c1_batch(self):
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
            field_sources={'seller': {'page':1, 'text':'Original Seller'}}, field_verifications=[])
        with patch('app.business_review.c1_workflow.settings.BUSINESS_REVIEW_C1_ENABLED',True), \
             patch('app.business_review.c1_workflow.C1Client',return_value=client):
            result = run_c1(SimpleNamespace(documents=[doc]), findings, _has_complete_source_location, review_all=True)
        self.assertEqual(len(requests),1)
        self.assertEqual(set(requests[0]['questions']), {'P','F','N','W'})
        state = json.loads(requests[0]['state'])
        self.assertEqual(state['documents'][0]['fields']['seller'],'Original Seller')
        self.assertEqual([f['status'] for f in findings[:4]], ['pass','fail','not_applicable','pass'])
        self.assertEqual(findings[1]['c1_review']['status'],'agrees')
        self.assertEqual(result['decided_nodes'],4)
        self.assertEqual(result['executed_nodes'],4)
        self.assertIn('C1复核', findings[0]['why'])
        self.assertFalse(any(s.get('rule_id') in {'P','F','N','W'} for s in result['skipped']))

