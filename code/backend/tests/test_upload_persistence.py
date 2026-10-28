"""Isolated synthetic uploads: no OCR, model, cloud or browser session dependency."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app import models
from app.database import Base, get_db
from app.parsing import jobs, task_submission
from app.parsing.registry import SCHEMA_VERSION
from app.routers.parsing import router as parsing_router
from app.routers.tasks import router as tasks_router
from app.security import create_access_token


class UploadPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.engine = create_engine('sqlite:///' + str(self.root / 'isolated.db'),
                                    connect_args={'check_same_thread': False})
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        with self.sessions() as db:
            db.add_all([models.User(username=name, display_name=name,
                hashed_password='not-a-real-account', role=role) for name, role in
                [('owner', models.Role.OPERATOR), ('review', models.Role.REVIEWER)]])
            db.commit()
            self.owner_id = db.query(models.User).filter_by(username='owner').one().id
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.parse_calls = []
        owner = self

        class OfflinePipeline:
            def __init__(self, progress=None):
                self.progress = progress

            def parse(self, uploads, run_id=None):
                owner.parse_calls.append(run_id)
                documents = []
                for i, item in enumerate(uploads):
                    documents.append(dict(doc_code=f'PI-{i + 1}', type_code='PAYMENT_INSTRUCTION',
                        source_filename=item['filename'], pdf_file=item['pdf_url'],
                        source_sha256=hashlib.sha256(Path(item['path']).read_bytes()).hexdigest(),
                        schema_version=SCHEMA_VERSION, issues=[], fields=[dict(key='amount', label='金额', value='125.50',
                            data_type='money', status='accepted', required=True,
                            source={'page': 1, 'bbox': [.1, .1, .5, .2]}, issues=[])]))
                return dict(documents=documents, suggested_borrower='Isolated synthetic applicant',
                    suggested_currency='CNY', suggested_amount='125.50')

            def close(self):
                pass

        self.pipeline_class = OfflinePipeline
        self.patches = [
            patch.dict(os.environ, {'PARSER_RUNS_DIR': str(self.root / 'runs')}),
            patch('app.routers.parsing.UPLOAD_DIR', self.root / 'uploads'),
            patch('app.config.UPLOAD_DIR', self.root / 'uploads'),
            patch.object(jobs, '_WORKER', self.worker),
            patch.object(jobs, '_CAPACITY', threading.BoundedSemaphore(2)),
            patch.object(jobs, 'ParsingPipeline', OfflinePipeline),
            patch.object(jobs, '_name_cache_origin'),
            patch.object(task_submission, 'SessionLocal', self.sessions),
            patch('app.routers.tasks._run_and_persist', return_value=[]),
        ]
        self.mocks = [mock.start() for mock in self.patches]
        self.review = self.mocks[-1]
        self.app = FastAPI()
        self.app.include_router(parsing_router)
        self.app.include_router(tasks_router)

        def isolated_db():
            with self.sessions() as db:
                yield db

        self.app.dependency_overrides[get_db] = isolated_db
        self.client = TestClient(self.app)
        self.owner = self.headers('owner', 'operator')
        self.reviewer = self.headers('review', 'reviewer')

    def tearDown(self):
        self.worker.shutdown(wait=True)
        self.client.close()
        for mock in reversed(self.patches):
            mock.stop()
        self.engine.dispose()
        self.tmp.cleanup()

    @staticmethod
    def headers(name, role):
        return {'Authorization': 'Bearer ' + create_access_token(name, role)}

    def upload(self, automatic=True):
        response = self.client.post('/api/parsing/runs', headers=self.owner,
            data={'create_task': str(automatic).lower()},
            files={'files': ('isolated-synthetic-payment.pdf', b'isolated synthetic bytes', 'application/pdf')})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()['run_id']

    def wait_run(self, run_id, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            run = jobs.read_run(run_id, self.owner_id)
            if predicate(run):
                return run
            threading.Event().wait(.02)
        self.fail('Isolated worker did not reach the expected state')

    def completed(self, run_id):
        return self.wait_run(run_id, lambda r: r.get('task_state') in {'completed', 'failed'})

    def test_upload_finishes_without_page_and_relogin_reads_same_task_in_both_roles(self):
        entered = threading.Event()
        release = threading.Event()
        self.addCleanup(release.set)

        def review(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('isolated review release timed out')
            return []

        self.review.side_effect = review
        run_id = self.upload()
        self.assertTrue(entered.wait(3))
        # Leaving the page sends no create-task request; the worker owns continuation.
        self.client.close()
        release.set()
        run = self.completed(run_id)
        self.assertEqual(run['task_state'], 'completed', run)
        self.client = TestClient(self.app)
        for headers in (self.headers('owner', 'operator'), self.headers('review', 'reviewer')):
            listing = self.client.get('/api/parsing/runs', headers=headers)
            self.assertEqual(listing.status_code, 200, listing.text)
            row = next(r for r in listing.json() if r['id'] == run_id)
            self.assertEqual(row['task_code'], run['task_code'])
            self.assertEqual(row['filenames'], ['isolated-synthetic-payment.pdf'])
            self.assertNotIn('result', row)
            self.assertNotIn('owner_id', row)
            tasks = self.client.get('/api/tasks', headers=headers).json()
            self.assertEqual([t['task_code'] for t in tasks], [run['task_code']])
        self.assertEqual(self.parse_calls, [run_id])
        self.assertEqual(self.review.call_count, 1)

    def test_failed_save_retains_result_and_retry_is_nonblocking_idempotent(self):
        self.review.side_effect = HTTPException(503, 'Isolated synthetic review failure')
        run_id = self.upload()
        failed = self.completed(run_id)
        self.assertEqual((failed['state'], failed['task_state']), ('completed', 'failed'))
        original = json.dumps(failed['result'], sort_keys=True)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 0)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 0)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def review(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('isolated review release timed out')
            return []

        self.review.side_effect = review
        response = self.client.post(f'/api/parsing/runs/{run_id}/task', headers=self.owner)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertTrue(entered.wait(3))
        started = time.monotonic()
        repeated = self.client.post(f'/api/parsing/runs/{run_id}/task', headers=self.owner)
        summary = self.client.get('/api/parsing/runs', headers=self.reviewer)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(repeated.status_code, 202, repeated.text)
        self.assertEqual(repeated.json()['task_state'], 'running')
        self.assertEqual(summary.json()[0]['task_state'], 'running')
        release.set()
        saved = self.completed(run_id)
        self.assertEqual(saved['task_state'], 'completed', saved)
        self.assertEqual(json.dumps(saved['result'], sort_keys=True), original)
        for _ in range(2):
            duplicate = self.client.post(f'/api/parsing/runs/{run_id}/task', headers=self.owner)
            self.assertEqual(duplicate.json()['task_code'], saved['task_code'])
        self.assertEqual(self.parse_calls, [run_id])
        self.assertEqual(self.review.call_count, 2)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 1)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 1)

    def test_restart_and_lost_postcommit_marker_recover_without_second_review(self):
        run_id = self.upload()
        saved = self.completed(run_id)
        self.assertEqual(saved['task_state'], 'completed', saved)
        # Simulate a process ending after DB commit but before writing its receipt marker.
        run = jobs.read_run(run_id, self.owner_id)
        run.pop('task_code')
        run.update(task_state='running', task_process='isolated-previous-process')
        jobs._write(run)
        run = jobs.read_run(run_id, self.owner_id)
        self.assertEqual(run['task_state'], 'interrupted')
        self.assertEqual(run['state'], 'completed')
        self.assertTrue(run['result']['documents'])
        response = self.client.post(f'/api/parsing/runs/{run_id}/task', headers=self.owner)
        self.assertEqual(response.status_code, 202, response.text)
        restored = self.completed(run_id)
        self.assertEqual(restored['task_code'], saved['task_code'])
        self.assertEqual(self.review.call_count, 1)
        self.assertEqual(self.parse_calls, [run_id])

    def test_legacy_parse_stays_a_draft_and_bounded_retry_keeps_receipt(self):
        run_id = self.upload(automatic=False)
        run = self.wait_run(run_id, lambda r: r['state'] == 'completed')
        self.assertNotIn('task_code', run)
        self.assertEqual(self.review.call_count, 0)
        self.assertEqual(self.client.get('/api/parsing/runs', headers=self.reviewer).json(), [])
        with patch.object(jobs, '_CAPACITY', threading.BoundedSemaphore(0)):
            full = self.client.post(f'/api/parsing/runs/{run_id}/task', headers=self.owner)
        self.assertEqual(full.status_code, 429, full.text)
        self.assertEqual(jobs.read_run(run_id, self.owner_id)['result'], run['result'])
        self.assertEqual(self.client.get('/api/parsing/runs', headers=self.owner).json(), [])

    def test_interrupted_parse_is_visible_and_not_reported_as_complete(self):
        run_id = 'f' * 32
        jobs._write(dict(id=run_id, owner_id=self.owner_id, state='running', process='isolated-old',
            create_task=True, created_at=jobs.now(), updated_at=jobs.now(), result=None,
            filenames=['isolated synthetic.pdf']))
        for headers in (self.owner, self.reviewer):
            summary = self.client.get('/api/parsing/runs', headers=headers)
            self.assertEqual(summary.status_code, 200, summary.text)
            self.assertEqual(summary.json()[0]['state'], 'interrupted')
            self.assertTrue(summary.json()[0]['detail'])
            self.assertIsNone(summary.json()[0]['task_code'])

    def test_completed_legacy_receipt_without_entry_flag_can_be_recovered(self):
        run_id = self.upload(automatic=False)
        run = self.wait_run(run_id, lambda r: r['state'] == 'completed')
        run.pop('create_task')  # Prior application versions did not record the entry.
        jobs._write(run)
        self.assertEqual(self.client.get('/api/parsing/runs', headers=self.owner).json()[0]['id'], run_id)
        response = self.client.post(f'/api/parsing/runs/{run_id}/task', headers=self.owner)
        self.assertEqual(response.status_code, 202, response.text)
        saved = self.completed(run_id)
        self.assertEqual(saved['task_state'], 'completed', saved)
        self.assertEqual(self.parse_calls, [run_id])

    def test_parallel_explicit_creates_bind_one_task_and_run_review_once(self):
        run_id = self.upload(automatic=False)
        run = self.wait_run(run_id, lambda r: r['state'] == 'completed')
        document = run['result']['documents'][0]
        payload = dict(submission_run_id=run_id, borrower='Isolated synthetic applicant',
            drawdown_currency='CNY', drawdown_amount='125.50', documents=[dict(
                parse_run_id=run_id, doc_code=document['doc_code'], type_code=document['type_code'],
                pdf_file=document['pdf_file'], fields={'amount': '125.50'})])
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def review(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('isolated review release timed out')
            return []

        self.review.side_effect = review

        second_flush = threading.Event()

        def before_flush(session, *_):
            if entered.is_set() and any(isinstance(item, models.ParsingTaskSubmission) for item in session.new):
                second_flush.set()

        event.listen(self.sessions, 'before_flush', before_flush)
        self.addCleanup(event.remove, self.sessions, 'before_flush', before_flush)

        def post():
            with TestClient(self.app) as client:
                return client.post('/api/tasks', headers=self.owner, json=payload)

        with ThreadPoolExecutor(max_workers=2) as requests:
            first = requests.submit(post)
            self.assertTrue(entered.wait(3))
            second = requests.submit(post)
            self.assertTrue(second_flush.wait(3))
            release.set()
            responses = [first.result(timeout=5), second.result(timeout=5)]
        self.assertTrue(all(r.status_code == 201 for r in responses), [r.text for r in responses])
        self.assertEqual(responses[0].json()['task_code'], responses[1].json()['task_code'])
        self.assertEqual(self.review.call_count, 1)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 1)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 1)

    def test_failed_review_cleanup_cannot_overwrite_a_queued_resume(self):
        close_entered, release_close = threading.Event(), threading.Event()
        queued_entered, release_queued = threading.Event(), threading.Event()
        self.addCleanup(release_close.set)
        self.addCleanup(release_queued.set)
        self.review.side_effect = [HTTPException(503, 'Isolated synthetic first-save failure'), []]
        original_finish = task_submission._finish_queued_task

        def close(_):
            close_entered.set()
            if not release_close.wait(5):
                raise RuntimeError('isolated cleanup release timed out')

        def hold_queued(run):
            queued_entered.set()
            if not release_queued.wait(5):
                raise RuntimeError('isolated queued release timed out')
            return original_finish(run)

        with patch.object(self.pipeline_class, 'close', close), \
                patch.object(task_submission, '_finish_queued_task', side_effect=hold_queued):
            run_id = self.upload()
            self.assertTrue(close_entered.wait(3))
            self.assertEqual(jobs.read_run(run_id, self.owner_id)['task_state'], 'failed')
            resumed = self.client.post(f'/api/parsing/runs/{run_id}/task', headers=self.owner)
            self.assertEqual(resumed.status_code, 202, resumed.text)
            self.assertEqual(resumed.json()['task_state'], 'queued')
            release_close.set()
            self.assertTrue(queued_entered.wait(3))
            self.assertEqual(jobs.read_run(run_id, self.owner_id)['task_state'], 'queued')
            release_queued.set()
            saved = self.completed(run_id)
        self.assertEqual(saved['task_state'], 'completed', saved)
        self.assertEqual(self.parse_calls, [run_id])
        self.assertEqual(self.review.call_count, 2)


if __name__ == '__main__':
    unittest.main()
