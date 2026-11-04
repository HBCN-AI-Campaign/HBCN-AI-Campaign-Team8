"""Independent API check: compact review keeps disposition and original evidence."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from app import models
from app.business_review import service
from . import test_field_verifications as fixtures


class IndependentBusinessReviewReadTests(unittest.TestCase):
    setUp = fixtures.FieldVerificationTests.setUp
    tearDown = fixtures.FieldVerificationTests.tearDown
    make_task = fixtures.FieldVerificationTests.make_task

    def test_compact_review_keeps_disposition_evidence_errors_and_full_audit(self):
        with patch('app.business_review.orchestration.run_and_persist'):
            code, doc_id = self.make_task()
        source = {'doc_code': 'DD-1', 'page': 2, 'bbox': [.1, .2, .3, .4],
                  'quote': 'Supplied original wording'}
        disposition = {'action': 'confirmed', 'actor_name': 'Reviewer A',
                       'reason': 'Checked supplied PDF', 'created_at': '2026-10-29T00:00:00Z'}
        finding = {'finding_id': 'SYNTHETIC-ONE', 'rule_id': 'SYNTHETIC-ONE',
                   'rule_name': 'Source comparison', 'dimension': 'A', 'tier': 'c1_initial_review',
                   'status': 'needs_review', 'raw_status': 'fail', 'requires_resolution': True,
                   'resolution': disposition, 'hard_rule_difference': True,
                   'reason': 'Amounts differ', 'reminder': ['Review the original'],
                   'confidence': .4, 'route': 'llm_fallback',
                   'evidence_refs': [source], 'evidence': [source],
                   'rule_result_before_c1': {'status': 'fail', 'why': 'Original mismatch'},
                   'candidate_reference': {'status': 'unverified', 'why': 'Candidate only',
                                           'evidence': [source]},
                   'c1_review': {'status': 'needs_review', 'reason': 'No proven match',
                                 'service_error': 'SYNTHETIC_SDK_ERROR',
                                  'trace': [{'large_duplicate': 'trace ' * 1000},
                                            {'analysis_issue': 'unsupported_evidence',
                                             'original_result': {'status': 'fail',
                                                                 'reason': 'CNY 100 differs from USD 90',
                                                                 'evidence': [source] * 100}}]},
                   'c1': {'items': {'SYNTHETIC-ONE': 'trace ' * 1000}},
                   'model_trace': [{'large_duplicate': 'trace ' * 1000}],
                   'reuse_basis': {'hash': 'synthetic-basis',
                                   'documents': [{'saved_input': 'snapshot ' * 1000}]}}
        decision = {'status': 'partial', 'executed_nodes': 1, 'decided_nodes': 0,
                    'unknown_nodes': 1, 'retryable': False,
                    'field_resolution': {'errors': [{'code': 'SYNTHETIC_FIELD_ERROR'}],
                                         'model_trace': [{'large_duplicate': 'trace ' * 1000}]},
                    'runs': [{'large_duplicate': 'trace ' * 1000}],
                    'calls': [{'large_duplicate': 'trace ' * 1000}],
                    'reuse_scope': {'documents': [{'saved_input': 'snapshot ' * 1000}]}}
        with self.sessions() as db:
            task = db.get(models.Document, doc_id).task
            run = models.BusinessReviewRun(task_id=task.id, input_hash=service.input_fingerprint(task),
                status='needs_review', findings=[deepcopy(finding)],
                decision_model=deepcopy(decision), advisories={})
            db.add(run)
            db.commit()
            run_id = run.id

        path = f'/api/tasks/{code}/business-review'
        compact = self.client.get(path, headers=self.operator)
        full = self.client.get(path + '?include_audit=true', headers=self.reviewer)
        self.assertEqual(compact.status_code, 200, compact.text)
        self.assertEqual(full.status_code, 200, full.text)
        self.assertEqual(self.client.get(path + '?include_audit=true').status_code, 401)
        small, complete = compact.json(), full.json()
        self.assertEqual(small['run_id'], complete['run_id'])
        self.assertTrue(small['is_current'])
        self.assertEqual(small['input_hash'], complete['input_hash'])
        self.assertEqual(small['status'], complete['status'])
        row = small['findings'][0]
        for key in ('resolution', 'evidence', 'candidate_reference',
                    'rule_result_before_c1', 'hard_rule_difference', 'reason', 'reminder'):
            self.assertEqual(row[key], finding[key], key)
        self.assertEqual(row['evidence_refs'][0]['quote'], source['quote'])
        self.assertEqual(row['evidence_refs'][0]['verification_status'], 'unknown')
        self.assertNotIn('page', row['evidence_refs'][0])
        self.assertNotIn('bbox', row['evidence_refs'][0])
        full_reference = complete['findings'][0]['evidence_refs'][0]
        self.assertEqual(full_reference['verification_status'], 'unknown')
        self.assertNotIn('page', full_reference)
        self.assertNotIn('bbox', full_reference)
        self.assertEqual(row['c1_review']['service_error'], 'SYNTHETIC_SDK_ERROR')
        self.assertEqual(row['c1_review']['reason'], 'No proven match')
        self.assertEqual(small['decision_model']['field_resolution']['errors'],
                         decision['field_resolution']['errors'])
        self.assertNotIn('c1', row)
        self.assertNotIn('model_trace', row)
        self.assertNotIn('reuse_basis', row)
        self.assertEqual(row['c1_review']['trace'], [{'analysis_issue': 'unsupported_evidence',
            'original_result': {'status': 'fail', 'reason': 'CNY 100 differs from USD 90'}}])
        self.assertNotIn('runs', small['decision_model'])
        self.assertNotIn('calls', small['decision_model'])
        self.assertNotIn('reuse_scope', small['decision_model'])
        self.assertEqual(complete['findings'][0]['resolution'], disposition)
        self.assertEqual(complete['findings'][0]['model_trace'], finding['model_trace'])
        self.assertEqual(complete['findings'][0]['reuse_basis'], finding['reuse_basis'])
        self.assertEqual(complete['decision_model']['reuse_scope'], decision['reuse_scope'])
        self.assertEqual(complete['findings'][0]['c1_review']['trace'], finding['c1_review']['trace'])
        self.assertLess(len(compact.content), len(full.content) // 2)
        with self.sessions() as db:
            saved = db.get(models.BusinessReviewRun, run_id)
            self.assertEqual(saved.findings, [finding])
            self.assertEqual(saved.decision_model, decision)


if __name__ == '__main__':
    unittest.main()
