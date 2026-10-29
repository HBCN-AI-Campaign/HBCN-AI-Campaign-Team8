"""Isolated synthetic uploads/real routers/native test queue; no paid services."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import threading
from unittest.mock import patch
import unittest

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app import models
from app.parsing import jobs
from tests import test_upload_persistence as fixture_module


class UploadTaskAcceptanceTests(unittest.TestCase):
    setUp = fixture_module.UploadPersistenceTests.setUp
    headers = staticmethod(fixture_module.UploadPersistenceTests.headers)
    upload = fixture_module.UploadPersistenceTests.upload
    drain = fixture_module.UploadPersistenceTests.drain
    receipt = fixture_module.UploadPersistenceTests.receipt

    def accepted(self, upload_id=None, data=b'isolated synthetic bytes'):
        response = self.client.post('/api/parsing/runs', headers=self.owner,
            data={'create_task': 'true', **({'upload_id': upload_id} if upload_id else {})},
            files={'files': ('isolated-synthetic-payment.pdf', data, 'application/pdf')})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()

    def detail(self, code, headers=None):
        response = self.client.get('/api/tasks/' + code, headers=headers or self.owner)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def assert_unparsed(self, accepted):
        detail = self.detail(accepted['task_code'])
        self.assertEqual(detail['borrower'], '')
        self.assertEqual(detail['drawdown_currency'], '')
        self.assertIsNone(detail['drawdown_amount'])
        self.assertIsNone(detail['customer_no'])
        self.assertEqual(detail['documents'], [])
        self.assertEqual(detail['result_counts'], {'pass': 0, 'fail': 0, 'warn': 0})
        self.assertEqual(detail['status'], 'pending')
        self.assertEqual(detail['execution']['stage'], 'parse')
        return detail

    def original_bytes(self, run_id):
        with self.sessions() as db:
            row = db.get(models.ExecutionRequest, run_id)
            original = jobs._material_path(row.payload['uploads'][0]['pdf_url'])
            return original, original.read_bytes()

    def test_real_task_queryable_during_slow_parse_then_same_task_filled_once(self):
        accepted = self.accepted()
        self.assertRegex(accepted['task_code'], r'^\d{4}-\d{4,}$')
        self.assertEqual(accepted['execution']['stage'], 'parse')
        self.assertEqual(accepted['execution']['status'], 'queued')
        initial = self.assert_unparsed(accepted)
        self.assertEqual(self.parse_calls, [])
        started, release = threading.Event(), threading.Event()
        original_parse = jobs.ParsingPipeline.parse

        def slow_parse(pipeline, uploads, run_id=None):
            started.set()
            if not release.wait(8):
                raise AssertionError('isolated slow parse was not released')
            return original_parse(pipeline, uploads, run_id=run_id)

        with patch.object(jobs.ParsingPipeline, 'parse', slow_parse), ThreadPoolExecutor(1) as pool:
            work = pool.submit(self.drain)
            try:
                self.assertTrue(started.wait(5))
                during = self.assert_unparsed(accepted)
                self.assertEqual(during['id'], initial['id'])
                self.assertEqual(during['execution']['status'], 'running')
                for headers in (self.owner, self.reviewer):
                    listing = self.client.get('/api/tasks', headers=headers)
                    self.assertEqual(listing.status_code, 200, listing.text)
                    self.assertEqual([row['task_code'] for row in listing.json()], [accepted['task_code']])
                self.assertEqual(self.review_calls, [])
            finally:
                release.set()
            work.result(timeout=10)
        completed = self.detail(accepted['task_code'])
        self.assertEqual((completed['id'], completed['created_at']), (initial['id'], initial['created_at']))
        self.assertEqual(completed['drawdown_amount'], '125.50')
        self.assertEqual(completed['borrower'], 'Isolated synthetic applicant')
        self.assertEqual(len(completed['documents']), 1)
        self.assertEqual(completed['execution']['stage'], 'review')
        self.assertEqual(completed['execution']['status'], 'completed')
        self.assertEqual(self.parse_calls, [accepted['run_id']])
        self.assertEqual(len(self.review_calls), 1)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 1)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 1)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(), 1)
            self.assertEqual({row.task_id for row in db.query(models.ExecutionRequest)}, {initial['id']})
            locks = {self.queue.connector.jobs[row.job_id]['lock']
                     for row in db.query(models.ExecutionRequest)}
            self.assertEqual(locks, {f"hbcn:task:{initial['id']}"})

    def test_relogin_before_parsing_keeps_task_and_original_for_both_roles(self):
        from fastapi.testclient import TestClient
        accepted = self.accepted()
        original, content = self.original_bytes(accepted['run_id'])
        self.client.close()
        self.client = TestClient(self.app)
        for headers in (self.headers('owner', 'operator'), self.headers('review', 'reviewer')):
            detail = self.detail(accepted['task_code'], headers)
            self.assertEqual(detail['execution']['status'], 'queued')
            self.assertEqual(detail['documents'], [])
            response = self.client.get('/api/parsing/runs', headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()[0]['task_code'], accepted['task_code'])
        self.assertEqual(original.read_bytes(), content)
        self.assertEqual(self.parse_calls, [])
        self.assertEqual(self.client.get('/api/tasks/' + accepted['task_code'] + '/business-review/report',
                                        headers=self.owner).status_code, 403)
        self.assertEqual(self.client.get('/api/tasks/' + accepted['task_code'] + '/business-review/report',
                                        headers=self.reviewer).status_code, 409)

    def test_parse_failure_retries_same_job_and_task_without_reupload(self):
        accepted = self.accepted()
        initial = self.assert_unparsed(accepted)
        path, content = self.original_bytes(accepted['run_id'])
        with patch.object(jobs.ParsingPipeline, 'parse', side_effect=TimeoutError('SYNTHETIC_PARSE_TIMEOUT')):
            self.drain()
        failed = self.assert_unparsed(accepted)
        self.assertEqual(failed['execution']['status'], 'failed')
        self.assertTrue(failed['execution']['retryable'])
        self.assertEqual(failed['execution']['detail'], self.receipt(accepted['run_id'])['detail'])
        responses = [self.client.post('/api/parsing/runs/' + accepted['run_id'] + '/task',
                                     headers=self.owner) for _ in range(2)]
        for response in responses:
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()['task_code'], accepted['task_code'])
            self.assertEqual(response.json()['execution']['job_id'], initial['execution']['job_id'])
        self.drain()
        recovered = self.detail(accepted['task_code'])
        self.assertEqual(recovered['id'], initial['id'])
        self.assertEqual(len(recovered['documents']), 1)
        self.assertEqual(path.read_bytes(), content)
        self.assertEqual(len(self.review_calls), 1)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 1)
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='parse').count(), 1)

    def test_result_binding_failure_keeps_identity_unknown_fields_and_original(self):
        accepted = self.accepted()
        initial = self.assert_unparsed(accepted)
        path, content = self.original_bytes(accepted['run_id'])
        self.save_failure = HTTPException(503, 'Synthetic review acceptance failure')
        self.drain()
        failed = self.detail(accepted['task_code'])
        self.assertEqual(failed['id'], initial['id'])
        self.assertEqual(failed['documents'], [])
        self.assertEqual(failed['borrower'], '')
        self.assertIsNone(failed['drawdown_amount'])
        self.assertEqual(failed['execution']['stage'], 'submit')
        self.assertEqual(failed['execution']['status'], 'failed')
        result = deepcopy(self.receipt(accepted['run_id'])['result'])
        self.save_failure = None
        for _ in range(2):
            response = self.client.post('/api/parsing/runs/' + accepted['run_id'] + '/task', headers=self.owner)
            self.assertEqual(response.status_code, 202, response.text)
        self.drain()
        self.assertEqual(self.detail(accepted['task_code'])['id'], initial['id'])
        self.assertEqual(self.receipt(accepted['run_id'])['result'], result)
        self.assertEqual(path.read_bytes(), content)
        self.assertEqual(self.parse_calls, [accepted['run_id']])
        self.assertEqual(len(self.review_calls), 1)

    def test_duplicate_http_acceptance_before_and_after_parse_never_creates_second_task(self):
        upload_id = 'a' * 32
        first = self.accepted(upload_id)
        path, content = self.original_bytes(first['run_id'])
        second = self.accepted(upload_id)
        self.assertEqual((second['run_id'], second['task_code']), (first['run_id'], first['task_code']))
        self.drain()
        third = self.accepted(upload_id)
        self.assertEqual((third['run_id'], third['task_code']), (first['run_id'], first['task_code']))
        self.assertEqual(third['state'], 'completed')
        self.assertEqual(self.original_bytes(first['run_id']), (path, content))
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 1)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 1)
            self.assertEqual(db.query(models.ExecutionRequest).count(), 3)
        self.assertEqual(len(self.review_calls), 1)
        self.assertEqual(self.parse_calls, [first['run_id']])

    def test_review_failure_retries_existing_review_without_parsing_or_binding_again(self):
        accepted = self.accepted()
        self.review_failure = TimeoutError('SYNTHETIC_REVIEW_TIMEOUT')
        self.drain()
        failed = self.detail(accepted['task_code'])
        self.assertEqual(failed['execution']['stage'], 'review')
        self.assertEqual(failed['execution']['status'], 'failed')
        self.assertTrue(failed['execution']['retryable'])
        self.assertEqual(len(failed['documents']), 1)
        self.review_failure = None
        for _ in range(2):
            response = self.client.post('/api/parsing/runs/' + accepted['run_id'] + '/task', headers=self.owner)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.json()['task_execution']['id'], failed['execution']['id'])
        self.drain()
        completed = self.detail(accepted['task_code'])
        self.assertEqual(completed['id'], failed['id'])
        self.assertEqual(completed['documents'], failed['documents'])
        self.assertEqual(completed['execution']['id'], failed['execution']['id'])
        self.assertEqual(completed['execution']['status'], 'completed')
        self.assertEqual(self.parse_calls, [accepted['run_id']])
        with self.sessions() as db:
            self.assertEqual(db.query(models.ExecutionRequest).filter_by(stage='review').count(), 1)
            self.assertEqual(db.query(models.ReviewTask).count(), 1)

    def test_unknown_recognition_stays_unknown_on_original_task(self):
        accepted = self.accepted()
        before = self.detail(accepted['task_code'])
        parse = jobs.ParsingPipeline.parse

        def unknown(pipeline, uploads, run_id=None):
            result = parse(pipeline, uploads, run_id=run_id)
            result.update(suggested_borrower=None, suggested_currency=None, suggested_amount=None)
            result['documents'][0]['fields'][0].update(value=None, status='missing', source=None)
            return result

        with patch.object(jobs.ParsingPipeline, 'parse', unknown):
            self.drain()
        after = self.detail(accepted['task_code'])
        self.assertEqual(after['id'], before['id'])
        self.assertEqual(after['borrower'], '')
        self.assertEqual(after['drawdown_currency'], '')
        self.assertIsNone(after['drawdown_amount'])
        self.assertIsNone(after['documents'][0]['fields']['amount'])
        self.assertEqual(len(self.review_calls), 1)

    def test_same_upload_identity_cannot_replace_accepted_original_or_purpose(self):
        upload_id = 'b' * 32
        accepted = self.accepted(upload_id)
        original = self.original_bytes(accepted['run_id'])
        for data in ({'create_task': 'true'}, {'create_task': 'false'}):
            response = self.client.post('/api/parsing/runs', headers=self.owner,
                data={**data, 'upload_id': upload_id},
                files={'files': ('isolated-synthetic-payment.pdf',
                    b'changed synthetic bytes' if data['create_task'] == 'true' else original[1], 'application/pdf')})
            self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.original_bytes(accepted['run_id']), original)
        self.assert_unparsed(accepted)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 1)

    def test_acceptance_transaction_failure_does_not_leave_visible_task(self):
        with patch('app.business_review.task_creation.create_upload_task', side_effect=SQLAlchemyError('synthetic')):
            response = self.client.post('/api/parsing/runs', headers=self.owner, data={'create_task': 'true'},
                files={'files': ('isolated.pdf', b'isolated synthetic bytes', 'application/pdf')})
        self.assertEqual(response.status_code, 503, response.text)
        with self.sessions() as db:
            self.assertEqual(db.query(models.ReviewTask).count(), 0)
            self.assertEqual(db.query(models.ParsingTaskSubmission).count(), 0)
            self.assertEqual(db.query(models.ExecutionRequest).count(), 0)
        originals = list((self.root / 'uploads').glob('*/*.pdf'))
        self.assertEqual(len(originals), 1)
        self.assertEqual(originals[0].read_bytes(), b'isolated synthetic bytes')
        self.assertEqual(self.parse_calls, [])

    def test_task_number_does_not_wait_for_recognition_and_access_rules_stay(self):
        first, second = self.accepted(), self.accepted()
        self.assertNotEqual(first['task_code'], second['task_code'])
        self.assertEqual(int(second['task_code'].split('-')[1]), int(first['task_code'].split('-')[1]) + 1)
        self.assert_unparsed(first)
        self.assert_unparsed(second)
        response = self.client.post('/api/parsing/runs', headers=self.reviewer,
            data={'create_task': 'true'}, files={'files': ('isolated.pdf', b'synthetic', 'application/pdf')})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get('/api/tasks').status_code, 401)
        self.assertEqual(self.parse_calls, [])


if __name__ == '__main__':
    unittest.main()
