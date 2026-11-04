"""Actual JWT/auth dependencies and parsing routes with a single connection.

Only isolated SQLite/native test queue; no HTTP server, PG, OCR or AI calls.
"""
import unittest
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.pool import QueuePool

from tests import test_execution_state_contract as fixtures


class ParsingRouteSessionReuseTests(unittest.TestCase):
    def setUp(self):
        def one_connection(url, **options):
            return create_engine(url, **options, poolclass=QueuePool,
                connect_args={'check_same_thread': False},
                pool_size=1, max_overflow=0, pool_timeout=.05)

        with patch.object(fixtures, 'create_engine', one_connection):
            fixtures.ExecutionStateContractTests.setUp(self)
        from app.database import get_db
        from app.parsing import jobs
        from app.routers.parsing import router
        from app.security import create_access_token

        self.maximum_checked_out = self.checked_out = 0
        event.listen(self.engine, 'checkout', self.checkout)
        event.listen(self.engine, 'checkin', self.checkin)
        def dependency():
            with self.sessions() as db:
                yield db

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = dependency
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.headers = {'Authorization': 'Bearer ' + create_access_token(
            'execution-test-owner', 'operator')}
        self.other = {'Authorization': 'Bearer ' + create_access_token(
            'execution-test-other', 'operator')}
        session_patch = patch.object(jobs, '_sessions', return_value=self.sessions)
        self.nested_sessions = session_patch.start()
        self.addCleanup(session_patch.stop)

    def checkout(self, *_):
        self.checked_out += 1
        self.maximum_checked_out = max(self.maximum_checked_out, self.checked_out)

    def checkin(self, *_):
        self.checked_out -= 1

    def receipt(self, *, stage='parse'):
        from app.execution.service import import_completed_execution
        run_id = uuid.uuid4().hex
        result = {'documents': [], 'original_marker': 'isolated evidence'}
        with self.sessions() as db:
            import_completed_execution(db, execution_id=run_id, owner_id=101,
                stage=stage, batch_id=run_id, input_version='isolated-v1',
                payload={}, result=result)
            db.commit()
        return run_id, result

    def test_poll_authenticated_run_uses_one_connection(self):
        run_id, result = self.receipt()
        response = self.client.get('/api/parsing/runs/' + run_id, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['result']['original_marker'], result['original_marker'])
        self.assertNotIn('owner_id', response.json())
        self.nested_sessions.assert_not_called()
        self.assertEqual(self.maximum_checked_out, 1)
        self.assertEqual(self.checked_out, 0)

    def test_continue_accepts_once_and_retries_same_submit_without_parser(self):
        from app import models
        from app.parsing import jobs
        run_id, result = self.receipt()
        url = '/api/parsing/runs/' + run_id + '/task'
        with patch.object(jobs, 'ParsingPipeline') as parser:
            first = self.client.post(url, headers=self.headers)
            self.assertEqual(first.status_code, 202, first.text)
            repeated = self.client.post(url, headers=self.headers)
            self.assertEqual(repeated.status_code, 202, repeated.text)
            active = first.json()['task_execution']
            self.assertEqual(repeated.json()['task_execution']['id'], active['id'])
            self.queue_app.connector.jobs[active['job_id']]['status'] = 'failed'
            with self.sessions() as db:
                db.get(models.ExecutionRequest, active['id']).error = {'code': 'ISOLATED_FAILURE'}
                db.commit()
            retry = self.client.post(url, headers=self.headers)
            self.assertEqual(retry.status_code, 202, retry.text)
            self.assertEqual(retry.json()['task_execution']['id'], active['id'])
            self.assertEqual(retry.json()['task_execution']['job_id'], active['job_id'])
            self.assertEqual(retry.json()['task_state'], 'queued')
            parser.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='submit').count(), 1)
            self.assertEqual(db.get(models.ExecutionRequest, run_id).result, result)
            self.assertIsNone(db.get(models.ExecutionRequest, active['id']).error)
        self.nested_sessions.assert_not_called()
        self.assertEqual(self.maximum_checked_out, 1)
        self.assertEqual(self.checked_out, 0)

    def test_auth_owner_and_stage_checks_still_apply(self):
        run_id, _ = self.receipt()
        wrong_stage, _ = self.receipt(stage='submit')
        for method, suffix in (('get', ''), ('post', '/task')):
            request = getattr(self.client, method)
            self.assertEqual(request('/api/parsing/runs/' + run_id + suffix).status_code, 401)
            self.assertEqual(request('/api/parsing/runs/' + run_id + suffix,
                headers=self.other).status_code, 404)
            self.assertEqual(request('/api/parsing/runs/' + wrong_stage + suffix,
                headers=self.headers).status_code, 404)
        self.nested_sessions.assert_not_called()
        self.assertEqual(self.checked_out, 0)

    def test_inflight_mapped_submit_is_only_observed_not_retried(self):
        from app import models
        from app.business_review.task_creation import create_upload_task
        from app.execution import service
        run_id, _ = self.receipt()
        with self.sessions() as db:
            task = create_upload_task(db, run_id, db.get(models.User, 101))
            child = service.accept_execution(db, owner_id=101, stage='submit', batch_id=run_id,
                input_version='isolated-v1', task_id=task.id, payload={'parse_run_id': run_id})
            child_id, job_id = child.id, child.job_id
            db.commit()
        self.queue_app.connector.workers[99] = datetime.now(timezone.utc)
        self.queue_app.connector.jobs[job_id].update(status='doing', worker_id=99)
        with patch.object(service, 'retry_execution', wraps=service.retry_execution) as retry:
            response = self.client.post('/api/parsing/runs/' + run_id + '/task', headers=self.headers)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()['task_execution']['id'], child_id)
            self.assertEqual(response.json()['task_state'], 'running')
            retry.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='submit').count(), 1)
        self.nested_sessions.assert_not_called()

    def test_failed_parse_retry_reuses_parse_identity_and_commits_error_clear(self):
        from app.models import ExecutionRequest
        run_id, result = self.receipt()
        with self.sessions() as db:
            row = db.get(ExecutionRequest, run_id)
            job_id = row.job_id
            row.error = {'code': 'ISOLATED_PARSE_FAILURE'}
            db.commit()
        self.queue_app.connector.jobs[job_id]['status'] = 'failed'
        response = self.client.post('/api/parsing/runs/' + run_id + '/task', headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()['execution']['id'], run_id)
        self.assertEqual(response.json()['execution']['job_id'], job_id)
        self.assertEqual(response.json()['state'], 'queued')
        with self.sessions() as db:
            row = db.get(ExecutionRequest, run_id)
            self.assertIsNone(row.error)
            self.assertEqual(row.result, result)
            self.assertEqual(db.query(ExecutionRequest).count(), 1)
        self.nested_sessions.assert_not_called()

    def test_commit_failure_rolls_back_acceptance_and_returns_503(self):
        from sqlalchemy.exc import SQLAlchemyError
        from sqlalchemy.orm import Session
        from app.models import ExecutionRequest
        run_id, _ = self.receipt()
        with patch.object(Session, 'commit', side_effect=SQLAlchemyError('isolated commit failure')) as commit:
            response = self.client.post('/api/parsing/runs/' + run_id + '/task', headers=self.headers)
        commit.assert_called_once_with()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.json()['detail']['code'], 'EXECUTION_UNAVAILABLE')
        with self.sessions() as db:
            self.assertEqual(db.query(ExecutionRequest).filter_by(stage='submit').count(), 0)
        # The native in-memory queue is not transactional; this verifies DB rollback only.
        self.assertEqual(self.checked_out, 0)

    def test_borrowed_session_does_not_commit_or_close_caller(self):
        from app.models import ExecutionRequest, User
        from app.parsing.task_submission import request_task
        run_id, _ = self.receipt()
        with self.sessions() as db:
            db.get(User, 101)  # Same checked-out connection as authentication.
            with patch.object(db, 'commit', wraps=db.commit) as commit:
                request_task(run_id, 101, db=db)
                commit.assert_not_called()
            self.assertTrue(db.in_transaction())
            db.rollback()
        with self.sessions() as db:
            self.assertEqual(db.query(ExecutionRequest).filter_by(stage='submit').count(), 0)
        self.nested_sessions.assert_not_called()
