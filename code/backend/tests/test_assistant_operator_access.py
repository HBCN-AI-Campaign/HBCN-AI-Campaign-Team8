"""Local JWT/SQLite permission checks; no external model or service calls."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import models
from app.assistant_collaboration import admit_run
from app.assistant_schemas import AssistantChatIn
from app.assistant_workspace import workspace_context
from app.database import get_db
from app.routers.assistant_rag import router as rag_router
from tests.test_assistant_api import AssistantApiTests


class OperatorAccessTests(unittest.TestCase):
    def setUp(self):
        AssistantApiTests.setUp(self)
        with self.session_factory() as db:
            db.add(models.ReviewTask(task_code='OPERATOR-OWN', borrower='Owner task',
                                    drawdown_currency='USD', drawdown_amount=100,
                                    submitted_by=self.operator_id))
            db.commit()
        self.temp = tempfile.TemporaryDirectory()
        self.files_patch = patch('app.assistant_workspace.WORKSPACE_ROOT', Path(self.temp.name))
        self.files_patch.start()

    def tearDown(self):
        self.files_patch.stop()
        self.temp.cleanup()
        AssistantApiTests.tearDown(self)

    def own_session(self):
        response = self.client.post('/api/assistant/v1/sessions', headers=self.operator_headers,
                                    json={'task_code': 'OPERATOR-OWN'})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()['id']

    def test_owner_task_and_private_session_boundaries(self):
        room = self.own_session()
        root = f'/api/assistant/v1/sessions/{room}'
        self.assertEqual(self.client.get(root, headers=self.operator_headers).status_code, 200)
        self.assertEqual(self.client.get(root, headers=self.reviewer_headers).status_code, 404)
        self.assertIn(room, [item['id'] for item in self.client.get('/api/assistant/v1/sessions', headers=self.operator_headers).json()])
        self.assertEqual(self.client.post('/api/assistant/v1/sessions', headers=self.operator_headers,
                                         json={'task_code': 'REVIEWER-ONLY'}).status_code, 404)
        with self.session_factory() as db:
            db.query(models.ReviewTask).filter_by(task_code='OPERATOR-OWN').update({'submitted_by': self.reviewer_id})
            db.commit()
        self.assertEqual(self.client.get(root, headers=self.operator_headers).status_code, 404)
        self.assertNotIn(room, [item['id'] for item in self.client.get('/api/assistant/v1/sessions', headers=self.operator_headers).json()])

    def test_attachments_and_run_scoped_read_only_tools(self):
        room = self.own_session()
        files = f'/api/assistant/v1/workspace/sessions/{room}/files'
        upload = self.client.post(files, headers=self.operator_headers, files={'file': ('note.txt', b'user context')})
        self.assertEqual(upload.status_code, 201, upload.text)
        self.assertEqual(self.client.get(files, headers=self.operator_headers).status_code, 200)
        self.assertEqual(self.client.get(files + '/' + upload.json()['id'], headers=self.operator_headers).content, b'user context')
        self.assertEqual(self.client.get(files, headers=self.reviewer_headers).status_code, 404)
        with self.session_factory() as db:
            user = db.get(models.User, self.operator_id)
            session = db.get(models.AssistantSession, room)
            run, _ = admit_run(db, user, session, AssistantChatIn(content='read', client_message_id='operator-read'))
            capability = workspace_context(db, room, user.id, run.id)
        headers = {'Authorization': 'Bearer ' + capability['token']}
        endpoint = '/api/assistant/v1/workspace/execute'
        read = self.client.post(endpoint, headers=headers, json={'action': 'read_business'})
        self.assertEqual(read.status_code, 200, read.text)
        self.assertEqual(read.json()['data']['task_code'], 'OPERATOR-OWN')
        write = self.client.post(endpoint, headers=headers, json={'action': 'update_task'})
        self.assertIn(write.status_code, (404, 422))
        self.assertEqual(self.client.post(endpoint, headers=self.operator_headers, json={'action': 'read_business'}).status_code, 403)

    def test_operator_owned_collaboration_does_not_grant_task_or_management_access(self):
        room = self.own_session()
        root = f'/api/assistant/v1/sessions/{room}'
        invited = self.client.post(root + '/members', headers=self.operator_headers, json={'user_id': self.reviewer_id})
        self.assertEqual(invited.status_code, 201, invited.text)
        for headers in (self.operator_headers, self.reviewer_headers):
            self.assertEqual(self.client.get(root, headers=headers).status_code, 200)
            self.assertEqual(self.client.get(root + '/members', headers=headers).status_code, 200)
            self.assertEqual(self.client.get(root + '/events', headers=headers).status_code, 200)
        self.assertEqual(self.client.post(root + '/messages', headers=self.operator_headers, json={'content': 'discussion'}).status_code, 201)
        self.assertEqual(self.client.post(root + '/members', headers=self.reviewer_headers, json={'user_id': self.operator_id}).status_code, 403)
        with patch('app.routers.assistant_collaboration.launch_run') as launch:
            run = self.client.post(root + '/runs', headers=self.operator_headers, json={'content': 'question', 'client_message_id': 'local-permission-check'})
            self.assertEqual(run.status_code, 202, run.text)
            launch.assert_called_once()
        self.assertEqual(self.client.post(root + f"/runs/{run.json()['id']}/cancel", headers=self.operator_headers).status_code, 200)

    def test_management_remains_reviewer_only(self):
        operations = [('GET', '/skill-library', None), ('POST', '/skill-library/custom', {'name':'x','desc':'x','instructions':'x'}),
                      ('PUT', '/skill-library/risk-review', None), ('POST', '/workspace/skill-draft', {'requirement':'x'})]
        for method, suffix, body in operations:
            with self.subTest(suffix=suffix):
                self.assertEqual(self.client.request(method, '/api/assistant/v1'+suffix, headers=self.operator_headers, json=body).status_code, 403)
        app = FastAPI()
        app.include_router(rag_router)
        app.dependency_overrides[get_db] = self.client.app.dependency_overrides[get_db]
        with TestClient(app) as client, patch('app.routers.assistant_rag._request') as upstream:
            for method, suffix, body in [('GET','/documents',None), ('POST','/documents',None), ('PUT','/documents/a/retrieval',{'enabled':True}), ('POST','/retrievals',{'query':'x'})]:
                self.assertEqual(client.request(method, '/api/assistant/v1/rag'+suffix, headers=self.operator_headers,json=body).status_code,403)
            upstream.assert_not_called()

    def test_operator_can_open_shared_citation_without_personal_library_management(self):
        app = FastAPI()
        app.include_router(rag_router)
        app.dependency_overrides[get_db] = self.client.app.dependency_overrides[get_db]
        document = '00000000-0000-0000-0000-000000000001'
        response = Mock()
        response.json.return_value = {'document': {'id': document}, 'pages': []}
        with TestClient(app) as client, patch('app.routers.assistant_rag._request', new=AsyncMock(return_value=response)) as upstream:
            read = client.get(f'/api/assistant/v1/rag/library/documents/{document}/content', headers=self.operator_headers)
            self.assertEqual(read.status_code, 200, read.text)
            upstream.assert_awaited_once_with('GET', f'/api/v1/documents/{document}/content')

