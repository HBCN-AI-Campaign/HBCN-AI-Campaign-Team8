"""Committed review recovery with isolated native queue facts and model substitutes."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import models
from app.business_review import execution
from app.business_review.service import input_fingerprint
from app.execution import service
from app.execution.queue import get_queue_app
from app.execution.registry import current_job
from app.workbench_mail_models import WorkbenchMailVersion
from tests import test_workbench_mail as fixtures


class CommittedReviewRecoveryTests(unittest.TestCase):
    def setUp(self):
        f = self.fixture = fixtures.WorkbenchMailTests(methodName='runTest')
        f.setUp()
        self.addCleanup(f.tearDown)
        self.snapshot = {'snapshot_hash': 'a' * 64}
        f.run.decision_model = {'rule_settings_snapshot': {'status': 'recorded', **self.snapshot}}
        f.db.commit()
        self.mail = f.save()
        self.queue = get_queue_app(f.engine)
        with f.sessions() as db:
            row = service.accept_execution(db, owner_id=f.maker.id, stage='review',
                batch_id='committed-review', task_id=f.task.id, input_version=input_fingerprint(f.task),
                payload={'actor_id': f.maker.id, 'rule_settings_snapshot': deepcopy(self.snapshot),
                         'change_scope': {'kind': 'full', 'force_review': True}})
            self.result = dict(task_id=f.task.id, task_code=f.task.task_code,
                               review_run_id=f.run.id, input_hash=f.run.input_hash)
            row.result = deepcopy(self.result)
            db.commit()
            self.job_id = row.job_id
            self.request = {key: deepcopy(getattr(row, key)) for key in
                            ('id', 'task_id', 'input_version', 'result', 'stage', 'payload')}
        self.queue.connector.workers[1] = datetime.now(timezone.utc)
        self.queue.connector.jobs[self.job_id].update(status='doing', worker_id=1, attempts=0)
        token = current_job.set(dict(job_id=self.job_id, worker_id=1, attempts=0))
        self.addCleanup(current_job.reset, token)
        sessions = patch.object(execution, 'SessionLocal', f.sessions)
        sessions.start()
        self.addCleanup(sessions.stop)
        catalog = patch('app.rule_management.service.capture_snapshot', return_value=deepcopy(self.snapshot))
        self.catalog = catalog.start()
        self.addCleanup(catalog.stop)

    def update_result(self, **changes):
        f = self.fixture
        with f.sessions() as db:
            row = db.get(models.ExecutionRequest, self.request['id'])
            row.result = {**row.result, **changes}
            db.commit()
            self.request['result'] = deepcopy(row.result)

    def assert_rejected_without_evaluation(self, error=ValueError):
        with patch('app.business_review.orchestration.evaluate_snapshot') as evaluate, \
             patch('app.business_review.orchestration.persist_snapshot_review') as persist:
            with self.assertRaises(error):
                execution._execute(self.request)
            evaluate.assert_not_called()
            persist.assert_not_called()

    def test_repeated_same_execution_returns_original_without_evaluation_or_mail_write(self):
        f = self.fixture
        with patch('app.business_review.orchestration.prepare_review_snapshot') as prepare, \
             patch('app.business_review.orchestration.evaluate_snapshot') as evaluate, \
             patch('app.business_review.orchestration.persist_snapshot_review') as persist, \
             patch('app.workbench_mail_service.update_mail') as mail:
            for _ in range(2):
                self.assertEqual(execution._execute(self.request), self.result)
            prepare.assert_not_called()
            evaluate.assert_not_called()
            persist.assert_not_called()
            mail.assert_not_called()
        self.assertEqual(f.db.query(models.BusinessReviewRun).count(), 1)
        self.assertEqual(f.db.query(WorkbenchMailVersion).count(), 1)
        self.assertEqual(f.db.get(WorkbenchMailVersion, self.mail.id).body, self.mail.body)

    def test_archived_task_only_finishes_execution_without_reopening(self):
        f = self.fixture
        f.task.status = models.TaskStatus.COMPLETED
        f.db.commit()
        self.assertEqual(execution._execute(self.request), self.result)
        f.db.refresh(f.task)
        self.assertEqual(f.task.status, models.TaskStatus.COMPLETED)

    def test_other_job_cannot_use_this_execution_receipt(self):
        token = current_job.set(dict(job_id=self.job_id + 1, worker_id=1, attempts=0))
        try:
            self.assert_rejected_without_evaluation(RuntimeError)
        finally:
            current_job.reset(token)

    def test_supplied_receipt_cannot_replace_the_original_execution_result(self):
        self.request['result']['review_run_id'] += 100
        self.assert_rejected_without_evaluation()

    def test_claimed_receipt_missing_from_original_execution_is_rejected(self):
        with self.fixture.sessions() as db:
            db.get(models.ExecutionRequest, self.request['id']).result = None
            db.commit()
        self.assert_rejected_without_evaluation()

    def test_committed_refresh_uses_the_same_recovery_without_refreshing_fields(self):
        with self.fixture.sessions() as db:
            db.get(models.ExecutionRequest, self.request['id']).stage = 'refresh'
            db.commit()
        self.request['stage'] = 'refresh'
        with patch('app.business_review.parsing_refresh.refresh_task_documents') as refresh:
            self.assertEqual(execution._execute(self.request), self.result)
        refresh.assert_not_called()

    def test_other_task_run_or_missing_run_is_rejected(self):
        f = self.fixture
        other = models.ReviewTask(task_code='OTHER-RECOVERY', borrower='Other',
            drawdown_currency='CNY', drawdown_amount=1, submitted_by=f.maker.id)
        f.db.add(other)
        f.db.flush()
        run = models.BusinessReviewRun(task_id=other.id, input_hash=f.run.input_hash,
            status='needs_review', findings=[], decision_model=f.run.decision_model, advisories={})
        f.db.add(run)
        f.db.commit()
        for run_id in (run.id, run.id + 100):
            with self.subTest(run_id=run_id):
                self.update_result(review_run_id=run_id)
                self.assert_rejected_without_evaluation()

    def test_newer_run_prevents_using_old_committed_receipt(self):
        f = self.fixture
        f.new_run(deepcopy(f.run.findings))
        self.assert_rejected_without_evaluation()

    def test_input_change_is_rejected_without_model_fallback(self):
        f = self.fixture
        f.task.borrower = 'Changed input'
        f.db.commit()
        self.assert_rejected_without_evaluation()

    def test_rule_change_or_missing_snapshot_proof_is_rejected(self):
        self.catalog.return_value = {'snapshot_hash': 'b' * 64}
        self.assert_rejected_without_evaluation()
        self.catalog.return_value = deepcopy(self.snapshot)
        self.request['payload']['rule_settings_snapshot'] = {}
        self.assert_rejected_without_evaluation()

    def test_missing_result_hash_or_unrecorded_run_proof_is_rejected(self):
        self.update_result(input_hash=None)
        self.assert_rejected_without_evaluation()
        self.update_result(input_hash=self.fixture.run.input_hash)
        self.fixture.run.decision_model = {}
        self.fixture.db.commit()
        self.assert_rejected_without_evaluation()

    def test_missing_or_changed_lease_is_rejected(self):
        token = current_job.set(None)
        try:
            self.assert_rejected_without_evaluation(RuntimeError)
        finally:
            current_job.reset(token)
        for changes in ({'attempts': 1}, {'abort_requested': True}, {'status': 'failed'}):
            with self.subTest(changes=changes):
                job = self.queue.connector.jobs[self.job_id]
                before = deepcopy(job)
                job.update(changes)
                self.assert_rejected_without_evaluation(RuntimeError)
                job.clear()
                job.update(before)
        self.queue.connector.workers[1] -= timedelta(minutes=2)
        self.assert_rejected_without_evaluation(RuntimeError)

    def test_no_committed_receipt_still_evaluates_and_persists_normally(self):
        f = self.fixture
        with f.sessions() as db:
            db.get(models.ExecutionRequest, self.request['id']).result = {'progress': {'phase': 'preparing'}}
            db.commit()
        self.request['result'] = None
        with patch('app.business_review.orchestration.evaluate_snapshot',
                   return_value=([], ([], {'status': 'completed'}), None)) as evaluate:
            result = execution._execute(self.request)
        evaluate.assert_called_once()
        self.assertNotEqual(result['review_run_id'], self.result['review_run_id'])
        with f.sessions() as db:
            self.assertEqual(db.get(models.ExecutionRequest, self.request['id']).result, result)

    def test_association_only_bypasses_review_recovery(self):
        self.request['payload']['association_only'] = True
        with patch.object(execution, '_execute_association', return_value={'association': 'unchanged'}) as association, \
             patch.object(execution, '_committed_review_result') as recovery:
            self.assertEqual(execution._execute(self.request), {'association': 'unchanged'})
        association.assert_called_once_with(self.request)
        recovery.assert_not_called()

    def test_outer_completion_failure_retries_committed_review_without_second_evaluation(self):
        f = self.fixture
        with f.sessions() as db:
            db.get(models.ExecutionRequest, self.request['id']).result = None
            db.commit()
        context = SimpleNamespace(job=SimpleNamespace(id=self.job_id, worker_id=1, attempts=0),
                                  should_abort=lambda: False)
        with patch.object(service, 'get_handler', return_value=execution._execute), \
             patch('app.business_review.orchestration.evaluate_snapshot', return_value=([], ([], {
                 'status': 'completed', 'rule_settings_snapshot': {'status': 'recorded', **self.snapshot}}), None)) as evaluate, \
             patch('app.workbench_mail_service.update_mail') as mail:
            with patch.object(service, 'complete_execution', side_effect=RuntimeError('synthetic final save failure')):
                with self.assertRaises(service.ExecutionFailure):
                    service.execute_request(f.engine, context, self.request['id'])
            with f.sessions() as db:
                committed = deepcopy(db.get(models.ExecutionRequest, self.request['id']).result)
                self.assertIsNotNone(committed['review_run_id'])
                self.assertIsNotNone(db.get(models.ExecutionRequest, self.request['id']).error)
            self.queue.connector.jobs[self.job_id]['attempts'] = 1
            context.job.attempts = 1
            service.execute_request(f.engine, context, self.request['id'])
            evaluate.assert_called_once()
            mail.assert_not_called()
        with f.sessions() as db:
            row = db.get(models.ExecutionRequest, self.request['id'])
            self.assertEqual(row.result['review_run_id'], committed['review_run_id'])
            self.assertIsNone(row.error)
            self.assertEqual(db.query(models.BusinessReviewRun).count(), 2)


if __name__ == '__main__':
    unittest.main()
