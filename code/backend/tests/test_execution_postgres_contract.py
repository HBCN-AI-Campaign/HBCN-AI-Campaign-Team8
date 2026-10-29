"""PostgreSQL-only acceptance of the shared business/queue transaction."""

import asyncio
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.orm import Session


class ExecutionPostgresContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        schema = os.getenv('BUSINESS_DATABASE_SCHEMA', '')
        if (os.getenv('BUSINESS_EXECUTION_MODE') != 'postgres'
                or os.getenv('EXECUTION_ACCEPTANCE_SCHEMA') != schema
                or not schema.startswith('hbcn_business_acceptance_')):
            raise unittest.SkipTest('Explicit isolated PostgreSQL acceptance schema is required')

        from app.database import engine, verify_business_schema

        verify_business_schema(engine)
        cls.engine = engine

    def test_acceptance_and_queue_job_rollback_in_one_transaction(self):
        from app.execution.service import accept_execution
        from app.models import ExecutionRequest, Role, User

        suffix = uuid.uuid4().hex
        batch_id = suffix
        user_id = 100_000_000 + (int(suffix[:7], 16) % 1_000_000_000)
        request_id = None
        job_id = None

        with self.engine.connect() as connection:
            transaction = connection.begin()
            try:
                with Session(bind=connection) as db:
                    db.add(User(id=user_id, username='execution-test-' + suffix,
                                display_name='Synthetic acceptance user',
                                hashed_password='synthetic', role=Role.OPERATOR))
                    db.flush()
                    first = accept_execution(db, owner_id=user_id, stage='parse',
                        batch_id=batch_id, input_version='synthetic-v1',
                        payload={'uploads': ['synthetic-reference']})
                    second = accept_execution(db, owner_id=user_id, stage='parse',
                        batch_id=batch_id, input_version='synthetic-v1',
                        payload={'uploads': ['synthetic-reference']})
                    db.flush()
                    request_id, job_id = first.id, first.job_id
                    self.assertEqual((second.id, second.job_id), (request_id, job_id))
                    self.assertEqual(db.scalar(select(ExecutionRequest.id).where(
                        ExecutionRequest.id == request_id)), request_id)
                    native = db.execute(text('SELECT status::text FROM procrastinate_jobs '
                        'WHERE id=:job_id'), {'job_id': job_id}).scalar_one()
                    self.assertEqual(native, 'todo')
            finally:
                transaction.rollback()

        with self.engine.connect() as connection:
            self.assertIsNone(connection.execute(text('SELECT id FROM execution_requests '
                'WHERE id=:request_id'), {'request_id': request_id}).scalar_one_or_none())
            self.assertIsNone(connection.execute(text('SELECT id FROM procrastinate_jobs '
                'WHERE id=:job_id'), {'job_id': job_id}).scalar_one_or_none())
            self.assertIsNone(connection.execute(text('SELECT id FROM users '
                'WHERE id=:user_id'), {'user_id': user_id}).scalar_one_or_none())

    def test_concurrent_duplicate_acceptance_has_one_committed_request_and_job(self):
        from app.execution.service import accept_execution
        from app.models import Role, User

        suffix = uuid.uuid4().hex
        user_id = 100_000_000 + (int(suffix[:7], 16) % 1_000_000_000)
        batch_id = suffix
        lock = 'hbcn:batch:' + batch_id

        def cleanup():
            with self.engine.begin() as connection:
                rows = connection.execute(text('SELECT id, job_id FROM execution_requests '
                    'WHERE owner_id=:owner AND batch_id=:batch'),
                    {'owner': user_id, 'batch': batch_id}).all()
                job_ids = {row.job_id for row in rows}
                job_ids.update(connection.execute(text('SELECT id FROM procrastinate_jobs '
                    'WHERE lock=:lock OR queueing_lock=:lock'), {'lock': lock}).scalars())
                for row in rows:
                    connection.execute(text('DELETE FROM execution_requests WHERE id=:id'),
                                       {'id': row.id})
                for job_id in job_ids:
                    connection.execute(text('DELETE FROM procrastinate_jobs WHERE id=:id'),
                                       {'id': job_id})
                connection.execute(text('DELETE FROM users WHERE id=:id'), {'id': user_id})

        self.addCleanup(cleanup)
        with self.engine.begin() as connection:
            connection.execute(User.__table__.insert().values(
                id=user_id, username='execution-test-' + suffix,
                display_name='Synthetic concurrent user', hashed_password='synthetic',
                role=Role.OPERATOR,
            ))

        def submit():
            with Session(self.engine) as db:
                db.execute(text("SET LOCAL statement_timeout = '20s'"))
                row = accept_execution(db, owner_id=user_id, stage='parse',
                    batch_id=batch_id, input_version='synthetic-concurrent-v1',
                    payload={'uploads': ['synthetic-reference']})
                ids = row.id, row.job_id
                db.commit()
                return ids

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(submit)
            second = pool.submit(submit)
            self.assertEqual(first.result(timeout=30), second.result(timeout=30))

        with self.engine.connect() as connection:
            requests = connection.execute(text('SELECT id, job_id FROM execution_requests '
                'WHERE owner_id=:owner AND batch_id=:batch'),
                {'owner': user_id, 'batch': batch_id}).all()
            jobs = connection.execute(text('SELECT id FROM procrastinate_jobs '
                'WHERE lock=:lock OR queueing_lock=:lock'), {'lock': lock}).all()
            self.assertEqual(len(requests), 1)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(requests[0].job_id, jobs[0].id)

    def test_worker_heartbeat_controls_running_projection(self):
        """An old job with a live worker is running; a lost worker is not."""
        from app.execution.service import accept_execution, get_execution
        from app.models import Role, User

        suffix = uuid.uuid4().hex
        user_id = 100_000_000 + (int(suffix[:7], 16) % 1_000_000_000)
        batch_id = suffix
        worker_id = None
        job_id = None

        def cleanup():
            with self.engine.begin() as connection:
                connection.execute(text('DELETE FROM execution_requests WHERE owner_id=:owner '
                    'AND batch_id=:batch'), {'owner': user_id, 'batch': batch_id})
                if job_id is not None:
                    connection.execute(text('DELETE FROM procrastinate_jobs WHERE id=:id'),
                                       {'id': job_id})
                if worker_id is not None:
                    connection.execute(text('DELETE FROM procrastinate_workers WHERE id=:id'),
                                       {'id': worker_id})
                connection.execute(text('DELETE FROM users WHERE id=:id'), {'id': user_id})

        self.addCleanup(cleanup)
        with Session(self.engine) as db:
            db.add(User(id=user_id, username='execution-test-' + suffix,
                        display_name='Synthetic heartbeat user',
                        hashed_password='synthetic', role=Role.OPERATOR))
            db.flush()
            row = accept_execution(db, owner_id=user_id, stage='parse',
                batch_id=batch_id, input_version='synthetic-heartbeat-v1',
                payload={'uploads': ['synthetic-reference']})
            request_id, job_id = row.id, row.job_id
            worker_id = db.execute(text('SELECT worker_id FROM '
                'procrastinate_register_worker_v1()')).scalar_one()
            db.execute(text("UPDATE procrastinate_jobs SET status='doing', worker_id=:worker "
                'WHERE id=:job'), {'worker': worker_id, 'job': job_id})
            started = db.execute(text("UPDATE procrastinate_events SET at="
                "now() - interval '2 hours' WHERE job_id=:job AND type='started' "
                'RETURNING id'), {'job': job_id}).scalars().all()
            self.assertEqual(len(started), 1)
            db.commit()

        with Session(self.engine) as db:
            live = get_execution(db, request_id, user_id)
            self.assertEqual(live['state'], 'running')
            self.assertEqual(live['execution']['status'], 'running')

        # Advance only the queue's native heartbeat, not a second status field.
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE procrastinate_workers SET last_heartbeat="
                "now() - interval '2 minutes' WHERE id=:id"), {'id': worker_id})

        with Session(self.engine) as db:
            stale = get_execution(db, request_id, user_id)
            self.assertNotEqual(stale['state'], 'running')
            self.assertNotEqual(stale['execution']['status'], 'running')

    def test_native_stalled_query_is_available_to_recovery(self):
        from app.execution.queue import QUEUE, TASK, get_worker_app

        app = get_worker_app(self.engine)
        async def query():
            async with app.open_async():
                return await app.job_manager.get_stalled_jobs(
                    queue=QUEUE, task_name=TASK, seconds_since_heartbeat=60)

        jobs = asyncio.run(query(), **({'loop_factory': asyncio.SelectorEventLoop}
                                      if os.name == 'nt' else {}))
        self.assertIsInstance(jobs, list)

    def test_real_worker_claims_loses_heartbeat_and_recovers(self):
        from app.execution.service import accept_execution, get_execution
        from app.models import Role, User

        with self.engine.connect() as connection:
            self.assertEqual(connection.execute(text('SELECT count(*) FROM '
                'procrastinate_jobs')).scalar_one(), 0)
            self.assertEqual(connection.execute(text('SELECT count(*) FROM '
                'procrastinate_workers')).scalar_one(), 0)
            starting_job_id = connection.execute(text('SELECT coalesce(max(id), 0) '
                'FROM procrastinate_jobs')).scalar_one()

        suffix = uuid.uuid4().hex
        user_id = 100_000_000 + (int(suffix[:7], 16) % 1_000_000_000)
        processes = []
        worker_ids = set()
        temp = tempfile.TemporaryDirectory(prefix='hbcn-worker-probe-')
        self.addCleanup(temp.cleanup)
        marker = Path(temp.name, 'claimed.txt')
        job_id = None

        def stop_processes():
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)

        def cleanup():
            stop_processes()
            with self.engine.begin() as connection:
                connection.execute(text('DELETE FROM execution_requests WHERE '
                    'owner_id=:owner AND batch_id=:batch'),
                    {'owner': user_id, 'batch': suffix})
                recovery_ids = connection.execute(text('SELECT id FROM '
                    'procrastinate_jobs WHERE id>:start AND '
                    "task_name='hbcn.recover_stalled'"),
                    {'start': starting_job_id}).scalars().all()
                all_job_ids = recovery_ids + ([job_id] if job_id is not None else [])
                for candidate_id in all_job_ids:
                    connection.execute(text('DELETE FROM procrastinate_periodic_defers '
                        'WHERE job_id=:id'), {'id': candidate_id})
                    connection.execute(text('DELETE FROM procrastinate_jobs WHERE id=:id'),
                                       {'id': candidate_id})
                for worker_id in worker_ids:
                    connection.execute(text('DELETE FROM procrastinate_workers WHERE id=:id'),
                                       {'id': worker_id})
                connection.execute(text('DELETE FROM users WHERE id=:id'), {'id': user_id})

        self.addCleanup(cleanup)

        def launch(mode):
            process = subprocess.Popen([sys.executable, '-B', '-m',
                'tests.execution_worker_probe', mode, str(marker)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            processes.append(process)
            return process

        def status():
            with self.engine.connect() as connection:
                return connection.execute(text('SELECT status::text, worker_id, attempts '
                    'FROM procrastinate_jobs WHERE id=:id'), {'id': job_id}).one()

        def wait_until(predicate, process, seconds):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                observed = predicate()
                if observed:
                    return observed
                if process.poll() is not None:
                    self.fail(f'Production worker entry exited before task progress: {process.returncode}')
                time.sleep(0.5)
            self.fail(f'Production worker did not progress within {seconds} seconds')

        with Session(self.engine) as db:
            db.add(User(id=user_id, username='execution-test-' + suffix,
                        display_name='Synthetic worker user',
                        hashed_password='synthetic', role=Role.OPERATOR))
            db.flush()
            row = accept_execution(db, owner_id=user_id, stage='parse',
                batch_id=suffix, input_version='synthetic-worker-v1',
                payload={'uploads': ['synthetic-reference']})
            request_id, job_id = row.id, row.job_id
            db.commit()

        first = launch('block')
        running = wait_until(lambda: status() if marker.exists() and status()[0] == 'doing'
                             else None, first, 25)
        worker_ids.add(running[1])
        with Session(self.engine) as db:
            self.assertEqual(get_execution(db, request_id, user_id)['state'], 'running')
        with self.engine.connect() as connection:
            heartbeat_before = connection.execute(text('SELECT last_heartbeat FROM '
                'procrastinate_workers WHERE id=:id'), {'id': running[1]}).scalar_one()
        time.sleep(12)
        with self.engine.connect() as connection:
            heartbeat_after = connection.execute(text('SELECT last_heartbeat FROM '
                'procrastinate_workers WHERE id=:id'), {'id': running[1]}).scalar_one()
        self.assertGreater(heartbeat_after, heartbeat_before)
        with Session(self.engine) as db:
            self.assertEqual(get_execution(db, request_id, user_id)['state'], 'running')

        first.kill()
        first.wait(timeout=5)
        with Session(self.engine) as db:
            self.assertEqual(get_execution(db, request_id, user_id)['state'], 'running')
        with self.engine.begin() as connection:
            connection.execute(text("UPDATE procrastinate_workers SET last_heartbeat="
                "now() - interval '2 minutes' WHERE id=:id"), {'id': running[1]})
        with Session(self.engine) as db:
            pending = get_execution(db, request_id, user_id)
            self.assertNotEqual(pending['state'], 'running')
            self.assertTrue(pending['execution']['recovery_pending'])

        second = launch('complete')
        completed = wait_until(lambda: status() if status()[0] in {'succeeded', 'failed'}
                               else None, second, 80)
        if completed[1] is not None:
            worker_ids.add(completed[1])
        self.assertEqual(completed[0], 'succeeded')
        with Session(self.engine) as db:
            final = get_execution(db, request_id, user_id)
        self.assertEqual(final['state'], 'completed')
        self.assertEqual(final['result'], {'synthetic_probe': 'completed',
                                          'input_version': 'synthetic-worker-v1'})
        self.assertEqual(completed[2], 2)
        with self.engine.connect() as connection:
            started = connection.execute(text("SELECT count(*) FROM procrastinate_events "
                "WHERE job_id=:id AND type='started'"), {'id': job_id}).scalar_one()
        self.assertEqual(started, 2)

    def test_late_review_result_cannot_replace_current_business_result(self):
        from app import models
        from app.business_review.service import input_fingerprint
        from app.execution.service import accept_execution
        from app.business_review.orchestration import prepare_review_snapshot, persist_snapshot_review

        suffix = uuid.uuid4().hex
        user_id = 100_000_000 + (int(suffix[:7], 16) % 1_000_000_000)
        task_id = None
        job_ids = []

        def cleanup():
            with self.engine.begin() as connection:
                if task_id is not None:
                    for table in ('business_review_events', 'execution_requests',
                                  'check_results', 'business_review_runs', 'documents'):
                        connection.execute(text(f'DELETE FROM {table} WHERE task_id=:id'),
                                           {'id': task_id})
                    connection.execute(text('DELETE FROM review_tasks WHERE id=:id'),
                                       {'id': task_id})
                for job_id in job_ids:
                    connection.execute(text('DELETE FROM procrastinate_jobs WHERE id=:id'),
                                       {'id': job_id})
                connection.execute(text('DELETE FROM users WHERE id=:id'), {'id': user_id})

        self.addCleanup(cleanup)
        with Session(self.engine) as db:
            db.add(models.User(id=user_id, username='execution-test-' + suffix,
                display_name='Synthetic stale result user',
                hashed_password='synthetic', role=models.Role.OPERATOR))
            db.flush()
            task = models.ReviewTask(task_code='SYNTHETIC-' + suffix,
                borrower='Synthetic borrower', drawdown_currency='USD',
                status=models.TaskStatus.TO_RECHECK, submitted_by=user_id)
            task.documents = [models.Document(doc_code='DD',
                type_code=models.DocumentType.DRAWDOWN_INSTRUCTION,
                fields={'purpose': 'version one'}, field_sources={})]
            db.add(task)
            db.flush()
            task_id = task.id
            digest_v1 = input_fingerprint(task)
            db.add(models.BusinessReviewRun(task_id=task_id, input_hash=digest_v1,
                status='needs_review', findings=[], decision_model={'source': 'synthetic prior'}))
            db.add(models.CheckResult(task_id=task_id, rule_id='OLD',
                rule_name='Synthetic prior result', dimension='test', status='fail',
                why='Preserve prior result'))
            old_request = accept_execution(db, owner_id=user_id, stage='review',
                task_id=task_id, batch_id=f'task:{task_id}', input_version=digest_v1,
                payload={'actor_id': user_id})
            job_ids.append(old_request.job_id)
            db.commit()

        with Session(self.engine) as db:
            task = db.get(models.ReviewTask, task_id)
            snapshot, digest, previous = prepare_review_snapshot(db, task)
        self.assertEqual(digest, digest_v1)

        with Session(self.engine) as db:
            task = db.get(models.ReviewTask, task_id)
            task.documents[0].fields = {'purpose': 'version two'}
            digest_v2 = input_fingerprint(task)
            fresh = accept_execution(db, owner_id=user_id, stage='refresh',
                task_id=task_id, batch_id=f'task:{task_id}:doc:all',
                input_version=digest_v2, payload={'actor_id': user_id})
            job_ids.append(fresh.job_id)
            db.commit()
        self.assertNotEqual(digest_v1, digest_v2)

        with Session(self.engine) as db:
            with self.assertRaises(HTTPException) as raised:
                persist_snapshot_review(db, snapshot, digest, previous, [],
                    ([], {'status': 'completed'}), user_id)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail['code'], 'INPUT_VERSION_CHANGED')

        with Session(self.engine) as db:
            task = db.get(models.ReviewTask, task_id)
            self.assertEqual(task.documents[0].fields['purpose'], 'version two')
            self.assertEqual([row.rule_id for row in db.query(models.CheckResult)
                .filter_by(task_id=task_id).all()], ['OLD'])
            runs = db.query(models.BusinessReviewRun).filter_by(task_id=task_id).all()
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].input_hash, digest_v1)


if __name__ == '__main__':
    unittest.main()
