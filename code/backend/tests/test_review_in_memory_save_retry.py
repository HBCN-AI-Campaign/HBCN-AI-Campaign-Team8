"""Bounded save recovery while one worker still owns its detached AI evaluation."""
from copy import deepcopy
from datetime import datetime, timezone
import socket
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import event
from sqlalchemy.exc import DataError, IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session

from app import models, workbench_mail_service
from app.business_review import execution, orchestration
from app.business_review.service import input_fingerprint
from app.execution import service
from app.execution.queue import get_queue_app
from app.execution.registry import current_job
from app.workbench_mail_models import WorkbenchMailVersion
from tests import test_workbench_mail as fixtures


class TemporaryDatabaseFailure(Exception):
    sqlstate = '40001'


def transient():
    return OperationalError('synthetic save', {}, TemporaryDatabaseFailure())


class InMemorySaveRetryTests(unittest.TestCase):
    def setUp(self):
        f = self.fixture = fixtures.WorkbenchMailTests(methodName='runTest')
        f.setUp()
        self.addCleanup(f.tearDown)
        self.snapshot = {'snapshot_hash': 'a' * 64, 'review_model': 'deepseek-v4.1-flash'}
        self.mail = f.save()
        base = workbench_mail_service.prepare_mail_snapshot(f.db, f.task)
        plan = workbench_mail_service.plan_mail_update(base, f.run.findings)
        self.evaluation = (deepcopy(f.run.findings), {'status': 'completed',
            'rule_settings_snapshot': {'status': 'recorded', **self.snapshot},
            'workbench_mail_update': plan})
        self.original_evaluation = deepcopy(self.evaluation)
        # Match the worker's expired identities and disabled autoflush.
        f.sessions.configure(expire_on_commit=True, autoflush=False)
        self.queue = get_queue_app(f.engine)
        with f.sessions() as db:
            row = service.accept_execution(db, owner_id=f.maker.id, stage='review',
                batch_id='in-memory-save', task_id=f.task.id, input_version=input_fingerprint(f.task),
                payload={'actor_id': f.maker.id, 'rule_settings_snapshot': deepcopy(self.snapshot)})
            db.commit()
            self.request = {key: deepcopy(getattr(row, key)) for key in
                ('id', 'task_id', 'input_version', 'result', 'stage', 'payload')}
            self.job_id = row.job_id
        self.queue.connector.workers[1] = datetime.now(timezone.utc)
        self.queue.connector.jobs[self.job_id].update(status='doing', worker_id=1, attempts=0)
        token = current_job.set(dict(job_id=self.job_id, worker_id=1, attempts=0))
        self.addCleanup(current_job.reset, token)
        for mocked in (patch.object(execution, 'SessionLocal', f.sessions),
                       patch.object(execution.time, 'sleep'),
                       patch('app.rule_management.service.capture_snapshot', return_value=deepcopy(self.snapshot)),
                       patch.object(socket.socket, 'connect', side_effect=AssertionError('Offline only'))):
            started = mocked.start()
            self.addCleanup(mocked.stop)
            if mocked.attribute == 'capture_snapshot':
                self.catalog = started

    def execute(self, fail_count=1, *, error=None, after_rollback=None):
        real_persist, real_rollback = orchestration.persist_snapshot_review, Session.rollback
        saves = []
        mutated = False

        def persist(db, *args, **kwargs):
            saves.append(deepcopy(args[4]))  # evaluation passed to real persistence
            real_persist(db, *args, **kwargs)
            if len(saves) <= fail_count:
                raise error or transient()

        def rollback(db):
            nonlocal mutated
            real_rollback(db)
            if after_rollback and not mutated:
                mutated = True
                after_rollback()

        with patch.object(orchestration, 'evaluate_snapshot',
                          return_value=([], self.evaluation, None)) as evaluate, \
             patch.object(orchestration, 'persist_snapshot_review', side_effect=persist), \
             patch.object(Session, 'rollback', autospec=True, side_effect=rollback), \
             patch.object(workbench_mail_service, 'update_mail',
                          side_effect=AssertionError('Saving must not call mail AI')):
            try:
                return execution._execute(self.request)
            finally:
                self.assertEqual(evaluate.call_count, 1)
                self.assertEqual(self.evaluation, self.original_evaluation)
                self.save_count = len(saves)

    def assert_originals_only(self, runs=1):
        f = self.fixture
        with f.sessions() as db:
            self.assertEqual(db.query(models.BusinessReviewRun).count(), runs)
            self.assertEqual(db.query(WorkbenchMailVersion).count(), 1)
            self.assertEqual(db.get(WorkbenchMailVersion, self.mail.id).body, self.mail.body)
            self.assertNotIn('review_run_id', db.get(models.ExecutionRequest, self.request['id']).result or {})

    def test_transient_save_reuses_evaluation_and_mail_plan_after_full_rollback(self):
        result = self.execute()
        self.assertEqual(self.save_count, 2)
        f = self.fixture
        with f.sessions() as db:
            self.assertEqual(db.query(models.BusinessReviewRun).count(), 2)
            mails = db.query(WorkbenchMailVersion).order_by(WorkbenchMailVersion.id).all()
            self.assertEqual(len(mails), 2)
            self.assertEqual(mails[1].parent_version_id, self.mail.id)
            self.assertEqual(mails[1].review_run_id, result['review_run_id'])
            self.assertEqual(mails[0].body, self.mail.body)
            self.assertEqual(db.get(models.ExecutionRequest, self.request['id']).result, result)

    def test_exhausted_transient_saves_stop_after_three_without_new_model(self):
        with self.assertRaises(OperationalError):
            self.execute(fail_count=10)
        self.assertEqual(self.save_count, 3)
        self.assert_originals_only()

    def test_real_insert_flush_failure_rolls_back_failed_session_before_retry(self):
        inserts = 0
        def fail_insert(conn, cursor, statement, parameters, context, executemany):
            nonlocal inserts
            if statement.lstrip().upper().startswith('INSERT INTO BUSINESS_REVIEW_RUNS'):
                inserts += 1
                if inserts == 1:
                    raise transient()
        event.listen(self.fixture.engine, 'before_cursor_execute', fail_insert)
        try:
            self.execute(fail_count=0)
        finally:
            event.remove(self.fixture.engine, 'before_cursor_execute', fail_insert)
        self.assertEqual(inserts, 2)
        self.assertEqual(self.save_count, 2)
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(models.BusinessReviewRun).count(), 2)
            self.assertEqual(db.query(WorkbenchMailVersion).count(), 2)

    def test_nonrecoverable_database_errors_are_not_retried(self):
        for cls in (IntegrityError, DataError, ProgrammingError, OperationalError):
            with self.subTest(error=cls.__name__):
                with self.assertRaises(cls):
                    self.execute(error=cls('synthetic permanent failure', {}, Exception('permanent')))
                self.assertEqual(self.save_count, 1)
                self.assert_originals_only()

    def test_changed_input_prevents_second_save(self):
        def change():
            with self.fixture.sessions() as db:
                db.get(models.ReviewTask, self.request['task_id']).borrower = 'Changed after rollback'
                db.commit()
        with self.assertRaises(HTTPException) as caught:
            self.execute(after_rollback=change)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(self.save_count, 2)  # second persist refuses before writing
        self.assert_originals_only()

    def test_new_latest_run_prevents_second_save(self):
        def change():
            f = self.fixture
            with f.sessions() as db:
                db.add(models.BusinessReviewRun(task_id=f.task.id, input_hash=f.run.input_hash,
                    status='needs_review', findings=[], decision_model={}, advisories={}))
                db.commit()
        with self.assertRaises(HTTPException):
            self.execute(after_rollback=change)
        self.assert_originals_only(runs=2)

    def test_rule_or_selected_model_change_prevents_second_save(self):
        for delta in ({'snapshot_hash': 'b' * 64}, {'review_model': 'changed-model'}):
            with self.subTest(delta=delta):
                self.catalog.return_value = deepcopy(self.snapshot)
                def change():
                    self.catalog.return_value = {**self.snapshot, **delta}
                with self.assertRaisesRegex(ValueError, 'INPUT_VERSION_CHANGED'):
                    self.execute(after_rollback=change)
                self.assertEqual(self.save_count, 1)
                self.assert_originals_only()

    def test_changed_execution_binding_prevents_second_save(self):
        def change():
            with self.fixture.sessions() as db:
                row = db.get(models.ExecutionRequest, self.request['id'])
                row.payload = {**row.payload, 'rule_settings_snapshot': {'snapshot_hash': 'b' * 64}}
                db.commit()
        with self.assertRaisesRegex(ValueError, 'INPUT_VERSION_CHANGED'):
            self.execute(after_rollback=change)
        self.assertEqual(self.save_count, 1)
        self.assert_originals_only()

    def test_lost_worker_attempt_or_abort_prevents_second_save(self):
        job = self.queue.connector.jobs[self.job_id]
        for delta in ({'attempts': 1}, {'abort_requested': True}):
            with self.subTest(delta=delta):
                before = deepcopy(job)
                try:
                    with self.assertRaisesRegex(RuntimeError, 'EXECUTION_LEASE_EXPIRED'):
                        self.execute(after_rollback=lambda: job.update(delta))
                    self.assertEqual(self.save_count, 1)
                    self.assert_originals_only()
                finally:
                    job.clear()
                    job.update(before)

    def test_missing_lease_does_not_enable_local_save_retry(self):
        token = current_job.set(None)
        try:
            with self.assertRaisesRegex(RuntimeError, 'EXECUTION_LEASE_EXPIRED'):
                self.execute()
            self.assertEqual(self.save_count, 1)
            self.assert_originals_only()
        finally:
            current_job.reset(token)

    def test_ambiguous_commit_uses_existing_4b_receipt_without_second_insert(self):
        real_commit = Session.commit
        evaluated = False
        failed = False
        def evaluate(*args, **kwargs):
            nonlocal evaluated
            evaluated = True
            return [], self.evaluation, None
        def commit(db):
            nonlocal failed
            real_commit(db)
            if evaluated and not failed:
                failed = True
                raise OperationalError('synthetic lost commit acknowledgement', {}, Exception(),
                                       connection_invalidated=True)
        with patch.object(orchestration, 'evaluate_snapshot', side_effect=evaluate) as ai, \
             patch.object(orchestration, 'persist_snapshot_review', wraps=orchestration.persist_snapshot_review) as save, \
             patch.object(Session, 'commit', autospec=True, side_effect=commit):
            result = execution._execute(self.request)
        self.assertEqual(ai.call_count, 1)
        self.assertEqual(save.call_count, 1)
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(models.BusinessReviewRun).count(), 2)
            self.assertEqual(db.query(WorkbenchMailVersion).count(), 2)
            self.assertEqual(db.get(models.ExecutionRequest, self.request['id']).result, result)


if __name__ == '__main__':
    unittest.main()
