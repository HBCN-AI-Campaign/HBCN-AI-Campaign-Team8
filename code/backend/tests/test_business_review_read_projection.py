"""Real router on isolated SQLite, synthetic stored receipts; no AI or OCR."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from sqlalchemy.orm import sessionmaker

from app import models
from app.business_review import read_digest, service
from app.business_review.read_projection import display_review, review_for_display
from app.business_review.supplements import supplement_input_digest
from . import test_field_verifications as fixtures


class BusinessReviewReadProjectionTests(unittest.TestCase):
    setUp = fixtures.FieldVerificationTests.setUp
    tearDown = fixtures.FieldVerificationTests.tearDown
    make_task = fixtures.FieldVerificationTests.make_task

    def install_review(self, *, service_error=False):
        # This suite tests stored-read paths, not the SDK. Task creation in the
        # isolated adapter otherwise launches a synchronous business review.
        with patch('app.business_review.orchestration.run_and_persist'):
            code, doc_id = self.make_task()
        evidence = [{'doc_code': 'DD-1', 'page': 1, 'bbox': [.1, .2, .3, .4],
            'quote': 'Synthetic original evidence ' * 100, 'value': None}]
        row = {'status': 'needs_review', 'reason': 'Synthetic reason', 'confidence': .5,
            'reminder': ['Synthetic reminder'], 'route': 'llm_fallback', 'evidence_refs': evidence,
            'trace': [{'output': 'Synthetic execution history ' * 1000}]}
        if service_error:
            row['service_error'] = 'synthetic_unavailable'
        finding = {'finding_id': 'SYNTHETIC', 'rule_id': 'SYNTHETIC', 'rule_name': 'Synthetic rule',
            'dimension': 'A', 'tier': 'c1_initial_review', 'status': 'needs_review', 'raw_status': 'fail',
            'requires_resolution': True, 'hard_rule_difference': True, 'resolution': None,
            'why': row['reason'], 'reason': row['reason'], 'reminder': row['reminder'],
            'confidence': .5, 'route': row['route'], 'evidence_refs': evidence, 'evidence': evidence,
            'rule_result_before_c1': {'raw_status': 'fail', 'status': 'fail', 'why': 'Synthetic code result'},
            'candidate_reference': {'status': 'unverified', 'why': 'Synthetic candidate', 'evidence': evidence},
            'c1': {'items': {'SYNTHETIC': deepcopy(row)}}, 'model_trace': deepcopy(row['trace']),
            'c1_review': deepcopy(row)}
        model = {'status': 'partial', 'executed_nodes': 1, 'decided_nodes': 0,
            'provisional_nodes': 0, 'unknown_nodes': 1, 'runs': [{'items': {'SYNTHETIC': deepcopy(row)}}],
            'calls': [{'trace': deepcopy(row['trace'])}], 'retryable': service_error,
            'field_resolution': {'status': 'partial', 'attempted_ids': ['DD-1:amount'], 'applied_ids': [],
                'errors': [{'id': 'DD-1:amount', 'code': 'SYNTHETIC_ERROR'}], 'model_trace': deepcopy(row['trace'])}}
        model['rule_settings_snapshot'] = {'status': 'recorded', 'format': 'rule-settings/1',
            'snapshot_hash': 'a' * 64, 'versions': {}}
        with self.sessions() as db:
            task = db.get(models.Document, doc_id).task
            run = models.BusinessReviewRun(task_id=task.id, input_hash=service.input_fingerprint(task),
                status='needs_review', findings=[finding], decision_model=model,
                advisories={'SYNTHETIC': {'status': 'available', 'answer': 'Synthetic opinion',
                    'full_answer': 'Synthetic full opinion', 'citations': evidence}})
            db.add(run)
            db.add(models.Supplement(task_id=task.id, seq=2, supplement_type='fields'))
            db.commit()
            return code, doc_id, run.id, deepcopy(run.findings), deepcopy(run.decision_model)

    def test_default_matches_full_business_results_sources_errors_and_dispositions(self):
        code, doc_id, run_id, findings, model = self.install_review()
        path = f'/api/tasks/{code}/business-review'
        compact = self.client.get(path, headers=self.operator)
        full = self.client.get(path + '?include_audit=true', headers=self.reviewer)
        self.assertEqual(compact.status_code, 200, compact.text)
        self.assertEqual(full.status_code, 200, full.text)
        current, complete = compact.json(), full.json()
        expected_findings, expected_model = display_review(complete['findings'], complete['decision_model'])
        self.assertEqual(current, {**complete, 'findings': expected_findings, 'decision_model': expected_model})
        self.assertTrue(current['is_current'])
        self.assertEqual(current['review_version']['rule_snapshot_hash'], 'a' * 64)
        self.assertEqual(complete['review_version'], current['review_version'])
        self.assertEqual(len(current['review_version']['binding_hash']), 64)
        self.assertTrue(current['retryable'])
        self.assertEqual(current['findings'][0]['evidence_refs'], expected_findings[0]['evidence_refs'])
        if findings[0]['evidence_refs']:
            self.assertEqual(current['findings'][0]['evidence_refs'][0]['verification_status'], 'unknown')
        self.assertEqual(current['findings'][0]['evidence'], findings[0]['evidence'])
        self.assertEqual(current['findings'][0]['rule_result_before_c1'], findings[0]['rule_result_before_c1'])
        self.assertEqual(current['decision_model']['field_resolution']['errors'], model['field_resolution']['errors'])
        self.assertEqual(complete['decision_model'], model)
        self.assertEqual(complete['findings'][0]['model_trace'], findings[0]['model_trace'])
        self.assertIsNotNone(current['findings'][0]['completion_blocked_reason'])
        self.assertIsNone(current['findings'][0]['resolution_blocked_reason'])
        self.assertLess(len(compact.content), len(full.content) // 2)
        self.assertEqual(self.client.get(path + '?include_audit=true').status_code, 401)
        self.assertEqual(self.client.get(path + '/report', headers=self.operator).status_code, 403)
        self.assertEqual(self.client.get(path + '/report', headers=self.reviewer).status_code, 409)
        with self.sessions() as db:
            stored = db.get(models.BusinessReviewRun, run_id)
            self.assertEqual(stored.findings, findings)
            self.assertEqual(stored.decision_model, model)

    def test_digest_is_computed_once_and_supplement_version_is_identical(self):
        code, doc_id, run_id, _, _ = self.install_review()
        with self.sessions() as db:
            expected = supplement_input_digest(db.get(models.Document, doc_id).task)
        with patch.object(read_digest, 'input_fingerprint', wraps=read_digest.input_fingerprint) as fingerprint, \
                patch('app.business_review.supplements.input_fingerprint',
                      side_effect=AssertionError('GET must reuse the same computed snapshot')):
            response = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(fingerprint.call_count, 1)
        self.assertEqual(response.json()['current_supplement_digest'], expected)

    def test_write_response_uses_existing_projection_without_changing_full_audit(self):
        code, doc_id, run_id, findings, model = self.install_review(service_error=True)
        with self.sessions() as db:
            task = db.get(models.Document, doc_id).task
            run = db.get(models.BusinessReviewRun, run_id)
            full = service.run_response(run, task, current_input_digest=run.input_hash)
            from app.business_review.read_projection import compact_run_response
            compact = compact_run_response(run, task, current_input_digest=run.input_hash)
            expected_findings, expected_model = display_review(full['findings'], full['decision_model'])
            self.assertEqual(compact, {**full, 'findings': expected_findings, 'decision_model': expected_model})
            self.assertTrue(compact['retryable'])
            self.assertEqual(compact['findings'][0]['c1_review']['service_error'], 'synthetic_unavailable')
            self.assertEqual(compact['findings'][0]['evidence'], findings[0]['evidence'])
            self.assertNotIn('calls', compact['decision_model'])
            self.assertNotIn('trace', compact['findings'][0]['c1_review'])
            self.assertEqual(run.findings, findings)
            self.assertEqual(run.decision_model, model)

    def test_resolution_reuses_the_locked_input_digest_and_persists_event(self):
        code, doc_id, run_id, _, _ = self.install_review()
        with patch.object(service, 'input_fingerprint', wraps=service.input_fingerprint) as fingerprint:
            response = self.client.post(f'/api/tasks/{code}/business-review/resolve',
                headers=self.reviewer, json={'finding_id': 'SYNTHETIC',
                    'action': 'acknowledge', 'reason': ''})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(fingerprint.call_count, 1)
        self.assertTrue(response.json()['is_current'])
        self.assertEqual(response.json()['current_input_digest'], response.json()['input_hash'])
        self.assertEqual(response.json()['findings'][0]['resolution']['action'], 'acknowledge')
        with self.sessions() as db:
            self.assertEqual(len(db.query(models.BusinessReviewEvent).filter_by(run_id=run_id).all()), 1)
            self.assertEqual(db.get(models.BusinessReviewRun, run_id).findings[0]['resolution']['action'],
                'acknowledge')

    def test_resolution_response_survives_production_style_commit_expiration(self):
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=True)
        code, _, _, _, _ = self.install_review()
        response = self.client.post(f'/api/tasks/{code}/business-review/resolve',
            headers=self.reviewer, json={'finding_id': 'SYNTHETIC',
                'action': 'acknowledge', 'reason': ''})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['is_current'])
        self.assertEqual(response.json()['findings'][0]['resolution']['action'], 'acknowledge')

    def test_resolution_still_rejects_changed_inputs_under_lock(self):
        code, doc_id, run_id, _, _ = self.install_review()
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            doc.fields = {**doc.fields, 'purpose': 'Synthetic changed purpose'}
            db.commit()
        response = self.client.post(f'/api/tasks/{code}/business-review/resolve',
            headers=self.reviewer, json={'finding_id': 'SYNTHETIC',
                'action': 'acknowledge', 'reason': ''})
        self.assertEqual(response.status_code, 409, response.text)
        with self.sessions() as db:
            self.assertEqual(db.query(models.BusinessReviewEvent).filter_by(run_id=run_id).count(), 0)

    def test_process_report_only_preloads_verifications_for_currentness_once(self):
        code, _, _, _, _ = self.install_review()
        with patch.object(service, 'eager_load_verifications',
                wraps=service.eager_load_verifications) as preload:
            response = self.client.get(f'/api/tasks/{code}/business-review/process-report',
                headers=self.reviewer)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(preload.call_count, 1)

    def test_freshness_still_changes_after_input_edit_and_stored_audit_is_not_replaced(self):
        code, doc_id, run_id, findings, _ = self.install_review(service_error=True)
        with self.sessions() as db:
            doc = db.get(models.Document, doc_id)
            doc.fields = {**doc.fields, 'purpose': 'Synthetic changed purpose'}
            db.commit()
            compact = review_for_display(db, doc.task_id)
            self.assertNotIsInstance(compact, models.BusinessReviewRun)
            self.assertEqual(db.get(models.BusinessReviewRun, run_id).findings, findings)
        response = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()['is_current'])
        self.assertFalse(response.json()['retryable'])
        self.assertEqual(response.json()['findings'][0]['c1_review']['service_error'], 'synthetic_unavailable')

    def test_no_run_retains_truthful_not_run_response(self):
        code = 'SYNTHETIC-NO-RUN'
        with self.sessions() as db:
            db.add(models.ReviewTask(task_code=code, borrower='Synthetic borrower',
                drawdown_currency='USD', drawdown_amount=None))
            db.commit()
        response = self.client.get(f'/api/tasks/{code}/business-review', headers=self.operator)
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result['status'], 'not_run')
        self.assertFalse(result['is_current'])
        self.assertEqual(result['findings'], [])


if __name__ == '__main__':
    unittest.main()
