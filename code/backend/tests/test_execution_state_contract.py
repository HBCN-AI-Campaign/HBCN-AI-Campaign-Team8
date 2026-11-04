"""Isolated interface checks; PostgreSQL durability is tested separately."""

import os
import unittest
import uuid
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker


class ExecutionStateContractTests(unittest.TestCase):
    def setUp(self):
        if os.getenv('BUSINESS_EXECUTION_MODE') != 'isolated_test':
            self.skipTest('Run only with explicit BUSINESS_EXECUTION_MODE=isolated_test')

        from app.database import Base
        from app.models import Role, User
        from app.execution.queue import get_queue_app

        self.engine = create_engine('sqlite:///:memory:', future=True)
        Base.metadata.create_all(self.engine)
        self.addCleanup(self.engine.dispose)
        self.sessions = sessionmaker(bind=self.engine, future=True)
        self.queue_app = get_queue_app(self.engine)
        with self.sessions() as db:
            db.add_all([
                User(id=101, username='execution-test-owner', display_name='Test owner',
                     hashed_password='synthetic', role=Role.OPERATOR),
                User(id=102, username='execution-test-other', display_name='Other owner',
                     hashed_password='synthetic', role=Role.OPERATOR),
            ])
            db.commit()

    def accept(self, db, *, version='v1'):
        from app.execution.service import accept_execution

        return accept_execution(
            db, owner_id=101, stage='parse', batch_id=self.batch_id,
            input_version=version, payload={'uploads': ['synthetic-reference']},
        )

    def test_same_input_reuses_one_request_and_one_job(self):
        from app.execution.service import get_execution, list_executions

        self.batch_id = uuid.uuid4().hex
        with self.sessions() as db:
            first = self.accept(db)
            again = self.accept(db)
            self.assertEqual((again.id, again.job_id), (first.id, first.job_id))
            first_id, first_job = first.id, first.job_id
            db.commit()

        with self.sessions() as db:
            own = list_executions(db, 101)
            self.assertEqual([(row['id'], row['execution']['job_id']) for row in own],
                             [(first_id, first_job)])
            self.assertEqual(list_executions(db, 102), [])
            self.assertEqual(get_execution(db, first_id, 101)['execution']['status'], 'queued')
            with self.assertRaises(LookupError):
                get_execution(db, first_id, 102)

    def test_new_material_version_has_new_identity_and_keeps_old_result(self):
        from app.execution.service import get_execution, store_result

        self.batch_id = uuid.uuid4().hex
        with self.sessions() as db:
            old = self.accept(db, version='v1')
            old_id, old_job = old.id, old.job_id
            store_result(db, old_id, {'value': 'old synthetic result'})
            fresh = self.accept(db, version='v2')
            new_id, new_job = fresh.id, fresh.job_id
            db.commit()

        self.assertNotEqual((old_id, old_job), (new_id, new_job))
        with self.sessions() as db:
            previous = get_execution(db, old_id, 101)
            current = get_execution(db, new_id, 101)
            self.assertEqual(previous['result'], {'value': 'old synthetic result'})
            self.assertIsNone(current['result'])
            self.assertEqual(current['execution']['status'], 'queued')

    def test_queue_read_error_is_not_projected_as_an_empty_result(self):
        from app.execution import service
        from app.parsing import jobs

        self.batch_id = uuid.uuid4().hex
        with self.sessions() as db:
            request_id = self.accept(db).id
            db.commit()

        with patch.object(service, '_jobs', side_effect=SQLAlchemyError('synthetic queue outage')):
            with self.sessions() as db:
                with self.assertRaises(SQLAlchemyError):
                    service.list_executions(db, 101)
        with patch.object(service, '_job', side_effect=SQLAlchemyError('synthetic queue outage')):
            with patch.object(jobs, '_sessions', return_value=self.sessions):
                with self.assertRaises(HTTPException) as raised:
                    jobs.read_run(request_id, 101)
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(raised.exception.detail['code'], 'EXECUTION_UNAVAILABLE')

    def test_interrupted_retry_hint_agrees_with_available_server_action(self):
        from app.execution import service

        self.batch_id = uuid.uuid4().hex
        with self.sessions() as db:
            request_id = self.accept(db).id
            db.commit()

        for native in ('cancelled', 'aborted'):
            with self.subTest(native=native), patch.object(service, '_job', return_value={
                'status': native, 'attempts': 1, 'scheduled_at': None,
            }):
                with self.sessions() as db:
                    shown = service.get_execution(db, request_id, 101)['execution']
                    self.assertEqual(shown['status'], 'interrupted')
                    try:
                        service.retry_execution(db, request_id, 101)
                    except ValueError:
                        action_available = False
                    else:
                        action_available = True
                    self.assertEqual(shown['retryable'], action_available)


if __name__ == '__main__':
    unittest.main()
