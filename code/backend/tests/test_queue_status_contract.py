"""Synthetic, offline queue status contracts; never open application receipts or DB."""

from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Role, User
from app.parsing import jobs, task_submission


class HeldWorker:
    def __init__(self):
        self.calls = []

    def submit(self, function, *args):
        future = Future()
        self.calls.append((function, args, future))
        return future


class QueueStatusContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dir_patch = patch.object(jobs, 'data_dir', return_value=self.root / 'runs')
        self.dir_patch.start()
        self.addCleanup(self.dir_patch.stop)
        self.capacity_patch = patch.object(jobs, '_CAPACITY', threading.BoundedSemaphore(2))
        self.capacity_patch.start()
        self.addCleanup(self.capacity_patch.stop)
        self.run_ids = []
        self.addCleanup(self.clear_run_markers)

    def clear_run_markers(self):
        with task_submission._LOCK, jobs._LOCK:
            for run_id in self.run_ids:
                task_submission._ACTIVE.discard(run_id)
                task_submission._FUTURES.pop(run_id, None)
                jobs._TERMINAL_STATUS.pop(run_id, None)

    def receipt(self, **overrides):
        run = dict(id=uuid.uuid4().hex, owner_id=1, process=jobs._PROCESS,
            state='completed', created_at=jobs.now(), updated_at=jobs.now(),
            result={'documents': []}, create_task=True, filenames=['synthetic.pdf'])
        run.update(overrides)
        jobs._write(run)
        self.run_ids.append(run['id'])
        return run

    def test_windows_file_occupation_is_retried_but_permanent_failure_is_bounded(self):
        run = self.receipt(state='queued')
        replacement = dict(run, state='running')
        original_replace = Path.replace
        calls = []

        def occupied_then_free(source, target):
            calls.append(1)
            if len(calls) < 3:
                error = PermissionError(13, 'synthetic Windows file occupation')
                error.winerror = 32
                raise error
            return original_replace(source, target)

        with patch.object(Path, 'replace', occupied_then_free):
            jobs._write(replacement)
        self.assertEqual(json.loads(jobs._path(run['id']).read_text())['state'], 'running')
        self.assertEqual(len(calls), 3)

        def always_occupied(source, target):
            calls.append(1)
            error = PermissionError(13, 'synthetic permanent Windows file occupation')
            error.winerror = 32
            raise error

        with patch.object(Path, 'replace', always_occupied):
            with self.assertRaises(PermissionError):
                jobs._write(dict(run, state='completed'))
        self.assertLessEqual(len(calls), 10)
        self.assertEqual(json.loads(jobs._path(run['id']).read_text())['state'], 'running')

    def test_initial_running_write_failure_releases_active_marker(self):
        run = self.receipt(task_state='queued', task_process=jobs._PROCESS)
        original_write = jobs._write

        def reject_running(value):
            if value.get('task_state') == 'running':
                raise PermissionError('synthetic receipt write failure')
            return original_write(value)

        with patch.object(jobs, '_write', side_effect=reject_running), \
             patch.object(task_submission, 'SessionLocal', side_effect=AssertionError('no DB expected')):
            try:
                task_submission.finish_task(run)
            except PermissionError:
                pass
        self.assertNotIn(run['id'], task_submission._ACTIVE)

    def test_task_future_failure_is_visible(self):
        run = self.receipt(task_state='failed')
        worker = HeldWorker()
        with patch.object(jobs, '_WORKER', worker):
            queued = task_submission.request_task(run['id'], run['owner_id'])
            self.assertEqual(queued['task_state'], 'queued')
            self.assertEqual(len(worker.calls), 1)
            worker.calls[0][2].set_exception(RuntimeError('synthetic worker failure'))
        saved = jobs.read_run(run['id'], run['owner_id'])
        self.assertEqual(saved['task_state'], 'failed')
        self.assertTrue(saved.get('task_error'))
        self.assertNotIn(run['id'], task_submission._ACTIVE)
        # The held executor never invokes the worker wrapper, so its synthetic
        # exception tests the Future observer, not the wrapper's capacity release.

    def test_parse_future_failure_is_logged_and_not_left_queued(self):
        worker = HeldWorker()
        with patch.object(jobs, '_WORKER', worker):
            run_id = jobs.submit([{'filename': 'synthetic.pdf'}], 1, create_task=True)
            self.run_ids.append(run_id)
            self.assertEqual(len(worker.calls), 1)
            with self.assertLogs('app.parsing.jobs', level='ERROR') as captured:
                worker.calls[0][2].set_exception(RuntimeError('synthetic parse worker failure'))
        self.assertTrue(any('parse_future' in line for line in captured.output))
        self.assertEqual(jobs.read_run(run_id, 1)['state'], 'failed')

    def test_live_queued_window_is_single_submission_but_orphan_can_retry(self):
        worker = HeldWorker()
        with patch.object(jobs, '_WORKER', worker):
            live = self.receipt(task_state='failed')
            first = task_submission.request_task(live['id'], live['owner_id'])
            second = task_submission.request_task(live['id'], live['owner_id'])
            self.assertEqual((first['task_state'], second['task_state']), ('queued', 'queued'))
            self.assertEqual(len(worker.calls), 1)

            old = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            orphan = self.receipt(task_state='queued', task_process=jobs._PROCESS,
                                  updated_at=old)
            resumed = task_submission.request_task(orphan['id'], orphan['owner_id'])
            self.assertEqual(resumed['task_state'], 'queued')
            self.assertEqual(len(worker.calls), 2)

    def test_progress_receipt_failure_has_terminal_status_and_valid_receipt(self):
        run = self.receipt(state='queued', result=None, create_task=False)
        parsed = []

        class OfflinePipeline:
            def __init__(self, progress):
                self.progress = progress

            def parse(self, uploads, run_id):
                parsed.append(run_id)
                self.progress(stage='synthetic-progress')
                return {'documents': [], 'status': 'needs_review'}

            def close(self):
                pass

        original_write = jobs._write

        def reject_progress(value):
            if value.get('state') == 'running' and value.get('progress', {}).get('stage') == 'synthetic-progress':
                raise PermissionError('synthetic progress write failure')
            return original_write(value)

        self.assertTrue(jobs._CAPACITY.acquire(blocking=False))
        with patch.object(jobs, 'ParsingPipeline', OfflinePipeline), \
             patch.object(jobs, '_write', side_effect=reject_progress):
            jobs._execute(run, [])
        saved = jobs.read_run(run['id'], run['owner_id'])
        self.assertEqual(parsed, [run['id']])
        # The pipeline has not returned a result when its progress callback fails.
        # The durable receipt must say so rather than remaining queued/running.
        self.assertEqual(saved['state'], 'failed')
        self.assertIsNone(saved['result'])
        self.assertTrue(saved.get('detail'))
        self.assertEqual(json.loads(jobs._path(run['id']).read_text())['state'], 'failed')

    def test_failed_and_interrupted_save_statuses_are_visible_to_both_roles(self):
        failed = self.receipt(task_state='failed', task_error='synthetic save failed')
        interrupted = self.receipt(task_state='running', task_process='synthetic-old-process')
        engine = create_engine('sqlite:///' + str(self.root / 'isolated.db'))
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        with Session(engine) as db:
            for role in (Role.OPERATOR, Role.REVIEWER):
                user = User(id=failed['owner_id'], role=role)
                rows = task_submission.list_runs(user, db)
                by_id = {row['id']: row for row in rows}
                self.assertEqual(by_id[failed['id']]['task_state'], 'failed')
                self.assertEqual(by_id[interrupted['id']]['task_state'], 'interrupted')
                self.assertTrue(by_id[failed['id']]['detail'])
                self.assertTrue(by_id[interrupted['id']]['detail'])

if __name__ == '__main__':
    unittest.main()
