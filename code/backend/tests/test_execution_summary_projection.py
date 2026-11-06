"""Offline list projection contracts; no worker, network or live database."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import os
import unittest
import uuid
from unittest.mock import Mock, patch

from sqlalchemy import create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.execution import service
from app.execution.queue import get_queue_app
from app.models import ParsingTaskSubmission, ReviewTask, Role, User
from app.parsing.task_submission import list_runs


class ExecutionSummaryProjectionTests(unittest.TestCase):
    def setUp(self):
        if os.getenv('BUSINESS_EXECUTION_MODE') != 'isolated_test':
            self.skipTest('Requires isolated_test queue adapter')
        self.engine = create_engine('sqlite:///:memory:')
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=True)
        self.queue = get_queue_app(self.engine)
        with self.sessions() as db:
            db.add_all([User(id=owner, username=f'summary-{owner}',
                display_name='Synthetic user', hashed_password='synthetic',
                role=role) for owner, role in ((101, Role.OPERATOR),
                                                (102, Role.OPERATOR),
                                                (201, Role.REVIEWER))])
            db.commit()

    def accept_parse(self, db, owner, *, task_id=None):
        run_id = uuid.uuid4().hex
        row = service.accept_execution(db, owner_id=owner, stage='parse',
            batch_id=run_id, input_version='synthetic-v1', execution_id=run_id,
            task_id=task_id, payload={'create_task': True,
                'filenames': [f'{run_id}.pdf']})
        return row

    def test_list_selects_parse_summaries_without_large_results_or_per_row_reads(self):
        ids = []
        with self.sessions() as db:
            for owner in (101, 101, 101, 102):
                parent = self.accept_parse(db, owner)
                ids.append((parent.id, owner))
                parent.result = {'blob': 'x' * 1_000_000}
                self.queue.connector.jobs[parent.job_id]['status'] = 'succeeded'
                service.accept_execution(db, owner_id=owner, stage='submit',
                    batch_id=parent.batch_id, input_version=parent.input_version,
                    payload={'parse_run_id': parent.id})
            db.commit()

        selected = []
        def record(_connection, _cursor, statement, _parameters, _context, _executemany):
            if statement.lstrip().lower().startswith('select'):
                selected.append(statement.lower())
        event.listen(self.engine, 'before_cursor_execute', record)
        try:
            with patch.object(service, '_job', side_effect=AssertionError('per-row queue read')):
                with self.sessions() as db:
                    own = list_runs(SimpleNamespace(id=101, role=Role.OPERATOR), db)
        finally:
            event.remove(self.engine, 'before_cursor_execute', record)
        self.assertEqual({row['id'] for row in own}, {run_id for run_id, owner in ids if owner == 101})
        self.assertTrue(all(row['task_state'] == 'queued' for row in own))
        execution_queries = [sql for sql in selected if 'from execution_requests' in sql]
        self.assertEqual(len(execution_queries), 2)  # parse rows, then submit children
        # Only the small progress member may be read; never select the full blob.
        self.assertTrue(all(', execution_requests.result,' not in sql
                            and ', execution_requests.result \n' not in sql for sql in execution_queries))
        self.assertTrue(all('json_quote(json_extract(execution_requests.result' in sql for sql in execution_queries))
        self.assertIn('execution_requests.stage =', execution_queries[0])
        with self.sessions() as db:
            other = list_runs(SimpleNamespace(id=102, role=Role.OPERATOR), db)
            reviewer = list_runs(SimpleNamespace(id=201, role=Role.REVIEWER), db)
            detail = service.get_execution(db, ids[0][0], 101)
        self.assertEqual({row['id'] for row in other}, {ids[-1][0]})
        self.assertEqual({row['id'] for row in reviewer}, {run_id for run_id, _ in ids})
        self.assertEqual(len(detail['result']['blob']), 1_000_000)
        self.assertNotIn('result', own[0])

    def test_latest_submit_review_and_refresh_match_detail_including_failure_and_recovery(self):
        with self.sessions() as db:
            task = ReviewTask(task_code='SYNTHETIC-SUMMARY', borrower='Synthetic borrower',
                drawdown_currency='USD')
            db.add(task)
            db.flush()
            parent = self.accept_parse(db, 101, task_id=task.id)
            db.add(ParsingTaskSubmission(run_id=parent.id, task_id=task.id))
            parse_id, batch_id, task_id = parent.id, parent.batch_id, task.id
            self.queue.connector.jobs[parent.job_id]['status'] = 'succeeded'
            child = service.accept_execution(db, owner_id=101, stage='submit',
                batch_id=batch_id, input_version=parent.input_version,
                payload={'parse_run_id': parse_id}, task_id=task_id)
            child.error = {'code': 'SUBMIT_FAILED', 'message': '合成建单失败'}
            self.queue.connector.jobs[child.job_id]['status'] = 'failed'
            db.commit()

        def compare(expected_stage, expected_state, expected_code):
            with self.sessions() as db:
                summary = next(row for row in list_runs(
                    SimpleNamespace(id=101, role=Role.OPERATOR), db) if row['id'] == parse_id)
                detail = service.get_execution(db, parse_id, 101)
            for key in ('task_code', 'task_state', 'task_error', 'task_error_code', 'task_execution'):
                self.assertEqual(summary.get(key), detail.get(key), key)
            self.assertEqual(summary['task_code'], 'SYNTHETIC-SUMMARY')
            self.assertEqual(summary['task_execution']['stage'], expected_stage)
            self.assertEqual(summary['task_state'], expected_state)
            self.assertEqual(summary['task_error_code'], expected_code)

        compare('submit', 'failed', 'SUBMIT_FAILED')
        with self.sessions() as db:
            review = service.accept_execution(db, owner_id=201, stage='review',
                batch_id='review-'+batch_id, input_version='review-v1',
                payload={}, task_id=task_id)
            review.created_at = datetime.now(timezone.utc) + timedelta(seconds=1)
            db.commit()
        compare('review', 'queued', None)

        with self.sessions() as db:
            refresh = service.accept_execution(db, owner_id=201, stage='refresh',
                batch_id='refresh-'+batch_id, input_version='refresh-v1',
                payload={}, task_id=task_id)
            refresh.created_at = datetime.now(timezone.utc) + timedelta(seconds=2)
            refresh.error = {'code': 'REVIEW_FAILED', 'message': '合成审核失败'}
            refresh_id, refresh_job = refresh.id, refresh.job_id
            self.queue.connector.jobs[refresh_job]['status'] = 'failed'
            db.commit()
        compare('refresh', 'failed', 'REVIEW_FAILED')
        self.queue.connector.jobs[refresh_job]['status'] = 'doing'
        self.queue.connector.jobs[refresh_job]['worker_id'] = 999999
        with self.sessions() as db:
            row = db.get(service.ExecutionRequest, refresh_id)
            row.error = None  # Retry clears the previous attempt's error.
            db.commit()
        compare('refresh', 'interrupted', None)

    def test_postgres_queue_batch_uses_existing_tables_and_rejects_missing_job(self):
        db = SimpleNamespace(bind=SimpleNamespace(dialect=SimpleNamespace(name='postgresql')),
            execute=Mock())
        db.execute.return_value.mappings.return_value = [{'id': 11}, {'id': 22}]
        self.assertEqual(set(service._jobs(db, [22, 11, 11])), {11, 22})
        db.execute.assert_called_once()
        statement, parameters = db.execute.call_args.args
        self.assertEqual(parameters['ids'], [11, 22])
        compiled = statement.params(**parameters).compile(dialect=postgresql.dialect(),
            compile_kwargs={'render_postcompile': True}).string
        self.assertIn('FROM procrastinate_jobs j LEFT JOIN procrastinate_workers w', compiled)
        self.assertIn('j.id IN (%(ids_1)s, %(ids_2)s)', compiled)
        self.assertIn('recovery_pending', compiled)
        db.execute.return_value.mappings.return_value = [{'id': 11}]
        with self.assertRaises(NoResultFound):
            service._jobs(db, [11, 22])


if __name__ == '__main__':
    unittest.main()
