"""Real QueuePool(2, overflow=0), expired request objects, no model/network."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, event

from app.assistant_collaboration import launch_run
from app.routers.auth import router as auth_router
from tests import test_assistant_api as baseline


class AssistantPoolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        engine = create_engine('sqlite:///' + (Path(self.temp.name) / 'pool.db').as_posix(),
                               connect_args={'check_same_thread': False}, pool_size=2,
                               max_overflow=0, pool_timeout=.6)
        with patch.object(baseline, 'create_engine', return_value=engine):
            baseline.AssistantApiTests.setUp(self)
        self.session_factory.configure(expire_on_commit=True)
        self.client.app.include_router(auth_router)
        self.sql_on_event_loop = []
        def observe(conn, cursor, statement, parameters, context, many):
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return
            self.sql_on_event_loop.append(statement.split()[0])
        event.listen(engine, 'before_cursor_execute', observe)
        @self.client.app.get('/_pool_test_tick')
        async def tick():
            return {'alive': True}

    def tearDown(self):
        baseline.AssistantApiTests.tearDown(self)
        self.temp.cleanup()

    def room(self):
        response = self.client.post('/api/assistant/v1/sessions', headers=self.reviewer_headers,
                                    json={'task_code': 'REVIEWER-ONLY'})
        self.assertEqual(response.status_code, 201, response.text)
        return '/api/assistant/v1/sessions/' + str(response.json()['id'])

    def wait_for(self, condition):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if condition():
                return
            time.sleep(.01)
        self.fail('isolated worker did not reach expected state')

    def test_two_waiting_runs_release_pool_for_login_poll_cancel_and_completion(self):
        release = threading.Event()
        entered = []
        async def model(*args, **kwargs):
            entered.append(True)
            while not release.is_set():
                await asyncio.sleep(.01)
            yield {'event': 'assistant_result', 'answer': '请有权限的审核人员确认。', 'citations': []}
        with self.client, patch('app.assistant_service.run_agent_events', model):
            rooms = [self.room(), self.room()]
            runs = [self.client.post(room + '/runs', headers=self.reviewer_headers,
                                     json={'content': '等待受控模型', 'skill_id': 'term-explain'}) for room in rooms]
            self.assertTrue(all(response.status_code == 202 for response in runs))
            self.wait_for(lambda: len(entered) == 2)
            self.wait_for(lambda: self.engine.pool.checkedout() == 0)
            login = self.client.post('/api/auth/login', data={'username': 'reviewer-test', 'password': 'reviewer-test'})
            self.assertEqual(login.status_code, 200)
            for room in rooms:
                page = self.client.get(room + '/events', headers=self.reviewer_headers)
                self.assertEqual(page.status_code, 200)
                self.assertIsNotNone(page.json()['active_run'])
            cancel = self.client.post(rooms[0] + '/runs/' + runs[0].json()['id'] + '/cancel', headers=self.reviewer_headers)
            self.assertEqual(cancel.status_code, 200)
            release.set()
            for room in rooms:
                self.wait_for(lambda: self.client.get(room + '/events', headers=self.reviewer_headers).json()['active_run'] is None)
            self.wait_for(lambda: self.engine.pool.checkedout() == 0)
        self.assertEqual(self.sql_on_event_loop, [])

    def test_legacy_stream_releases_connection_while_waiting(self):
        release, entered = threading.Event(), threading.Event()
        async def model(*args, **kwargs):
            entered.set()
            while not release.is_set():
                await asyncio.sleep(.01)
            yield {'event': 'assistant_result', 'answer': '请有权限的审核人员确认。', 'citations': []}
        with self.client, patch('app.assistant_service.run_agent_events', model), ThreadPoolExecutor(1) as executor:
            room = self.room()
            response = executor.submit(self.client.post, room + '/messages/stream',
                                       headers=self.reviewer_headers, json={'content': '等待受控模型'})
            try:
                self.assertTrue(entered.wait(3))
                self.wait_for(lambda: self.engine.pool.checkedout() == 0)
                self.assertEqual(self.client.get(room, headers=self.reviewer_headers).status_code, 200)
            finally:
                release.set()
            self.assertIn('event: message_end', response.result(timeout=3).text)
        self.assertEqual(self.sql_on_event_loop, [])

    def test_saturated_pool_does_not_block_event_loop_or_capture_request_session(self):
        async def model(*args, **kwargs):
            yield {'event': 'assistant_result', 'answer': '请有权限的审核人员确认。', 'citations': []}
        with self.client, patch('app.assistant_service.run_agent_events', model):
            room = self.room()
            with patch('app.routers.assistant_collaboration.launch_run'):
                response = self.client.post(room + '/runs', headers=self.reviewer_headers, json={'content': '受控池等待'})
            run_id = response.json()['id']
            held = [self.engine.connect(), self.engine.connect()]
            async def start_existing():
                with self.session_factory() as request_db:
                    launch_run(request_db, run_id, '受控池等待', None)
                # The admission Session is now closed before worker/callback use.
            try:
                self.client.portal.call(start_existing)
                time.sleep(.03)
                started = time.monotonic()
                tick = self.client.get('/_pool_test_tick')
                self.assertEqual(tick.status_code, 200)
                self.assertLess(time.monotonic() - started, .3)
            finally:
                for connection in held:
                    connection.close()
            self.wait_for(lambda: self.client.get(room + '/events', headers=self.reviewer_headers).json()['active_run'] is None)
            self.wait_for(lambda: self.engine.pool.checkedout() == 0)
        self.assertEqual(self.sql_on_event_loop, [])
