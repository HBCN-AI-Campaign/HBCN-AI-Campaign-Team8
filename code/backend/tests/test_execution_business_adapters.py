"""Isolated synthetic adapter tests; no model/OCR calls or website records."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json
import unittest
import uuid
from unittest.mock import patch

from fastapi import HTTPException

from tests import test_execution_state_contract as state_fixtures


class ExecutionAdapterTests(unittest.TestCase):
    def setUp(self):
        state_fixtures.ExecutionStateContractTests.setUp(self)
        from app.rule_management.migrate import migrate
        migrate(self.engine, isolated_test=True)

    accept = state_fixtures.ExecutionStateContractTests.accept

    def active(self):
        from app.execution.registry import current_job
        self.batch_id = uuid.uuid4().hex
        with self.sessions() as db:
            row = self.accept(db)
            request_id, job_id = row.id, row.job_id
            db.commit()
        connector = self.queue_app.connector
        connector.workers[1] = datetime.now(timezone.utc)
        connector.jobs[job_id].update(status='doing', worker_id=1)
        token = current_job.set(dict(job_id=job_id, worker_id=1, attempts=0))
        self.addCleanup(current_job.reset, token)
        return request_id, job_id

    def test_heartbeat_projection_and_late_worker_fence(self):
        from app.execution.service import get_execution, store_result
        request_id, job_id = self.active()
        with self.sessions() as db:
            self.assertEqual(get_execution(db, request_id, 101)['state'], 'running')
        self.queue_app.connector.workers[1] -= timedelta(minutes=2)
        with self.sessions() as db:
            shown = get_execution(db, request_id, 101)
            self.assertEqual(shown['state'], 'interrupted')
            self.assertTrue(shown['execution']['recovery_pending'])
            self.assertFalse(shown['execution']['retryable'])
            self.assertIn('等待后台恢复', shown['detail'])
            with self.assertRaisesRegex(RuntimeError, 'EXECUTION_LEASE_EXPIRED'):
                store_result(db, request_id, {'late': 'synthetic'})
        self.assertEqual(self.queue_app.connector.jobs[job_id]['status'], 'doing')

    def test_replaced_attempt_cannot_overwrite_saved_result(self):
        from app.execution.service import get_execution, store_result
        request_id, job_id = self.active()
        with self.sessions() as db:
            store_result(db, request_id, {'real_result': 'synthetic original'})
            db.commit()
        self.queue_app.connector.workers[2] = datetime.now(timezone.utc)
        self.queue_app.connector.jobs[job_id].update(worker_id=2, attempts=1)
        with self.sessions() as db:
            with self.assertRaisesRegex(RuntimeError, 'EXECUTION_LEASE_EXPIRED'):
                store_result(db, request_id, {'late': 'synthetic'})
            self.assertEqual(get_execution(db, request_id, 101)['result'], {'real_result': 'synthetic original'})

    def test_parse_completion_creates_only_one_submit_identity(self):
        from app.execution.service import complete_execution
        from app.models import ExecutionRequest
        request_id, _ = self.active()
        with self.sessions() as db:
            row = db.get(ExecutionRequest, request_id)
            row.payload = {**row.payload, 'create_task': True}
            for _ in range(2):
                complete_execution(db, request_id, {'documents': ['synthetic reference']})
            db.commit()
            children = db.query(ExecutionRequest).filter_by(stage='submit').all()
            self.assertEqual(len(children), 1)
            self.assertEqual(children[0].payload['parse_run_id'], request_id)
            self.assertEqual(children[0].input_version, row.input_version)

    def test_failure_retry_retains_result_and_identity(self):
        from app.execution.service import retry_execution, store_result, get_execution
        request_id, job_id = self.active()
        with self.sessions() as db:
            store_result(db, request_id, {'partial': 'synthetic saved result'})
            db.commit()
        self.queue_app.connector.jobs[job_id]['status'] = 'failed'
        with self.sessions() as db:
            before = get_execution(db, request_id, 101)
            self.assertTrue(before['execution']['retryable'])
            after = retry_execution(db, request_id, 101)
            db.commit()
            self.assertEqual(after['execution']['job_id'], job_id)
            self.assertEqual(after['state'], 'queued')
            self.assertEqual(after['result'], before['result'])

    def test_diagnostic_preserves_cause_and_location_without_provider_secrets(self):
        from app.execution.service import _diagnostic
        secret = 'synthetic-secret-never-echoed'
        try:
            try:
                raise FileNotFoundError(2, secret, 'private-original.pdf')
            except FileNotFoundError as cause:
                raise HTTPException(502, 'generic wrapper') from cause
        except HTTPException as exc:
            detail = _diagnostic(exc, {'id': 'synthetic', 'stage': 'review'},
                                 SimpleNamespace(id=1, attempts=0))
        self.assertEqual(detail['category'], 'original_storage')
        self.assertEqual(detail['exception_chain'], ['HTTPException', 'FileNotFoundError'])
        self.assertEqual(detail['errno'], 2)
        self.assertTrue(detail['site'])
        self.assertNotIn(secret, json.dumps(detail))
        self.assertNotIn('private-original.pdf', json.dumps(detail))

    def test_creation_service_shares_caller_transaction_and_queues_review_without_ai(self):
        from app import models
        from app.business_review.task_creation import create_task
        from app.schemas import TaskCreate
        payload = TaskCreate(borrower='Synthetic isolated borrower', drawdown_currency='USD', documents=[
            {'doc_code': 'SYNTHETIC-DD', 'type_code': 'DRAWDOWN_INSTRUCTION'}])
        with self.sessions() as db, \
             patch('app.config.settings.BUSINESS_EXECUTION_MODE', 'postgres'), \
             patch('app.parsing.jobs.verified_document', return_value=({'purpose': 'Synthetic goods'}, {})), \
             patch('app.parsing.facility.attach_facility_context'), \
             patch('app.business_review.orchestration.evaluate_snapshot') as ai:
            task = create_task(db, payload, db.get(models.User, 101))
            self.assertTrue(db.in_transaction())
            request = db.query(models.ExecutionRequest).filter_by(stage='review').one()
            self.assertEqual(request.task_id, task.id)
            self.assertIsNone(task.drawdown_amount)
            ai.assert_not_called()
            db.rollback()
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 0)
            self.assertEqual(db.query(models.ExecutionRequest).count(), 0)

    def test_submit_worker_reuses_creation_service_and_does_not_duplicate_task(self):
        from decimal import Decimal
        from app import models
        from app.execution.service import accept_execution, import_completed_execution, get_execution
        from app.execution.submission import submit_task
        parse_id = uuid.uuid4().hex
        result = {'suggested_borrower': 'Synthetic isolated borrower', 'suggested_currency': 'USD',
            'suggested_amount': 0, 'documents': [{'doc_code': 'DD',
                'type_code': models.DocumentType.DRAWDOWN_INSTRUCTION.value,
                'fields': [{'key': 'purpose', 'value': 'Synthetic goods'}]}]}
        with self.sessions() as db:
            import_completed_execution(db, execution_id=parse_id, owner_id=101, stage='parse',
                batch_id='synthetic-distinct-batch', input_version='synthetic-v1', payload={}, result=result)
            child = accept_execution(db, owner_id=101, stage='submit', batch_id='synthetic-distinct-batch',
                input_version='synthetic-v1', payload={'parse_run_id': parse_id})
            request = {'id': child.id, 'owner_id': 101, 'payload': {'parse_run_id': parse_id}}
            db.commit()
        with patch('app.execution.submission.SessionLocal', self.sessions), \
             patch('app.parsing.jobs._sessions', return_value=self.sessions), \
             patch('app.config.settings.BUSINESS_EXECUTION_MODE', 'postgres'), \
             patch('app.parsing.jobs.verified_document', return_value=({'purpose': 'Synthetic goods'}, {})), \
             patch('app.parsing.facility.attach_facility_context'), \
             patch('app.business_review.orchestration.evaluate_snapshot') as ai:
            first = submit_task(request)
            second = submit_task(request)
            ai.assert_not_called()
        self.assertEqual(first, second)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 1)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 1)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(), 1)
            task = db.get(models.ReviewTask, first['task_id'])
            self.assertEqual(task.drawdown_amount, Decimal('0'))
            shown = get_execution(db, parse_id, 101)
            self.assertEqual(shown['task_code'], first['task_code'])
            self.assertEqual(shown['task_execution']['stage'], 'review')
            self.assertEqual(shown['task_state'], 'queued')
            self.assertEqual(get_execution(db, request['id'], 101)['result'], first)

    def test_group_borrower_receipt_recovery_rolls_back_and_reuses_same_submission(self):
        from app import models
        from app.execution.service import accept_execution, import_completed_execution, get_execution
        from app.execution.submission import submit_task
        parse_id = uuid.uuid4().hex
        group_text = '(1) Synthetic group borrower A; (2) Synthetic group borrower B; ' * 15
        result = {'suggested_borrower': group_text,
            'suggested_borrower_source': 'document_field:FACILITY_LETTER',
            'suggested_currency': 'CNY', 'suggested_amount': None,
            'facility_context': {'borrowers': [{'id': 'a'}, {'id': 'b'}], 'selected_borrower_id': None},
            'documents': [
                {'doc_code': 'FOL', 'type_code': 'FACILITY_LETTER',
                 'fields': [{'key': 'borrower', 'value': group_text}]},
                {'doc_code': 'PAY', 'type_code': 'PAYMENT_INSTRUCTION',
                 'fields': [{'key': 'remitter_name', 'value': 'Synthetic actual remitter'}]}]}
        with self.sessions() as db:
            import_completed_execution(db, execution_id=parse_id, owner_id=101, stage='parse',
                batch_id=parse_id, input_version='synthetic-v1', payload={}, result=result)
            child = accept_execution(db, owner_id=101, stage='submit', batch_id=parse_id,
                input_version='synthetic-v1', payload={'parse_run_id': parse_id})
            request = {'id': child.id, 'owner_id': 101, 'payload': {'parse_run_id': parse_id}}
            db.commit()
        with patch('app.execution.submission.SessionLocal', self.sessions), \
             patch('app.parsing.jobs._sessions', return_value=self.sessions), \
             patch('app.config.settings.BUSINESS_EXECUTION_MODE', 'postgres'), \
             patch('app.parsing.jobs.verified_document', return_value=({'purpose': 'Synthetic goods'}, {})), \
             patch('app.parsing.facility.attach_facility_context'), \
             patch('app.business_review.orchestration.evaluate_snapshot') as ai:
            # Inject failure after task/documents/mapping/review enqueue, before
            # the single commit. This is SQLite transaction validation, not PG.
            with patch('app.execution.submission.store_result', side_effect=RuntimeError('synthetic save failure')):
                with self.assertRaisesRegex(RuntimeError, 'synthetic save failure'):
                    submit_task(request)
            with self.sessions() as db:
                self.assertEqual(db.query(models.ReviewTask).count(), 0)
                self.assertEqual(db.query(models.Document).count(), 0)
                self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 0)
                self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(), 0)
                self.assertIsNone(get_execution(db, request['id'], 101)['result'])
                self.assertEqual(get_execution(db, parse_id, 101)['result'], result)
            saved = submit_task(request)
            self.assertEqual(submit_task(request), saved)
            ai.assert_not_called()
        with self.sessions() as db:
            task = db.get(models.ReviewTask, saved['task_id'])
            self.assertEqual(task.borrower, 'Synthetic actual remitter')
            self.assertEqual(saved['borrower_prefill']['source'], 'payment_remitter_assumption')
            self.assertEqual(db.query(models.ReviewTask).count(), 1)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 1)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='submit').count(), 1)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(), 1)
            self.assertEqual(get_execution(db, parse_id, 101)['result']['suggested_borrower'], group_text)

    def _review_worker_with_doubt(self, *, retryable):
        from app import models
        from app.business_review import execution
        from app.business_review.task_creation import create_task
        from app.execution.service import get_execution
        from app.rule_engine.base import RuleResult, Status
        from app.schemas import TaskCreate
        with self.sessions() as db, patch('app.config.settings.BUSINESS_EXECUTION_MODE', 'postgres'), \
                patch('app.parsing.jobs.verified_document', return_value=({'purpose': 'Synthetic goods'}, {})), \
                patch('app.parsing.facility.attach_facility_context'):
            task = create_task(db, TaskCreate(borrower='Synthetic borrower', drawdown_currency='CNY', documents=[
                {'doc_code': 'SYNTHETIC-DD', 'type_code': 'DRAWDOWN_INSTRUCTION'}]),
                               db.get(models.User, 101))
            row = db.query(models.ExecutionRequest).filter_by(stage='review').one()
            request = {key: getattr(row, key) for key in
                       ('id', 'task_id', 'input_version', 'result', 'stage', 'payload')}
            db.commit()
        c1_row = {'status': 'needs_review', 'reason': 'Synthetic evidence gap', 'final_approval': False}
        if retryable:
            c1_row['service_error'] = 'sdk_ReadTimeout'
        finding = {'finding_id': 'A', 'rule_id': 'A', 'status': 'needs_review',
                   'requires_resolution': True, 'c1_review': c1_row}
        raw = RuleResult('A', 'Synthetic review', 'A', Status.WARN)
        evaluation = ([finding], {'status': 'partial', 'retryable': retryable})
        with patch.object(execution, 'SessionLocal', self.sessions), \
             patch('app.business_review.orchestration.evaluate_snapshot',
                   return_value=([raw], evaluation, {'errors': []})):
            if retryable:
                with self.assertRaisesRegex(execution.IncompleteExecution, 'AI_EXECUTION_INCOMPLETE'):
                    execution._execute(request)
            else:
                execution._execute(request)
        with self.sessions() as db:
            saved = get_execution(db, request['id'], 101)['result']
            self.assertIsNotNone(saved['review_run_id'])
            review = db.get(models.BusinessReviewRun, saved['review_run_id'])
            self.assertEqual(review.status, 'needs_review')
            self.assertEqual(review.findings, [finding])
            self.assertEqual(review.decision_model['retryable'], retryable)
            self.assertEqual(db.get(models.ReviewTask, request['task_id']).status, models.TaskStatus.TO_RECHECK)

    def test_worker_completes_analysis_with_business_doubt_and_keeps_review_unapproved(self):
        self._review_worker_with_doubt(retryable=False)

    def test_worker_retains_partial_result_and_raises_for_true_technical_failure(self):
        self._review_worker_with_doubt(retryable=True)


class MaterialVersionAdapterTests(unittest.TestCase):
    def test_outdated_request_is_rejected_before_ai_independently_of_queue_expiry(self):
        from app.business_review import execution
        from tests.test_business_review_subtraction import SnapshotReviewTests
        fixture = SnapshotReviewTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        from sqlalchemy.orm import sessionmaker
        from app.business_review.service import input_fingerprint
        expected = input_fingerprint(fixture.task)
        fixture.task.documents[0].fields = {'purpose': 'newer synthetic material'}
        fixture.db.commit()
        request = dict(task_id=fixture.task.id, input_version=expected, result=None,
                       stage='review', payload={'actor_id': None})
        with patch.object(execution, 'SessionLocal', sessionmaker(bind=fixture.engine)), \
             patch('app.business_review.orchestration.evaluate_snapshot') as ai:
            with self.assertRaisesRegex(ValueError, 'INPUT_VERSION_CHANGED'):
                execution._execute(request)
            ai.assert_not_called()
        from app.models import BusinessReviewRun
        self.assertEqual(fixture.db.query(BusinessReviewRun).count(), 1)
