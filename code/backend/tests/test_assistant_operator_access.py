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

    def test_assistant_libraries_are_available_but_private_skills_remain_owner_scoped(self):
        prefix = '/api/assistant/v1'
        library = prefix + '/skill-library'
        self.assertEqual(self.client.get(library, headers=self.operator_headers).status_code, 200)
        created = self.client.post(library + '/custom', headers=self.operator_headers,
            json={'name': 'Own skill', 'desc': 'Private context', 'instructions': 'Explain only.'})
        self.assertEqual(created.status_code, 201, created.text)
        skill_id = created.json()['id']
        for method, suffix, payload in [
            ('GET', f'/{skill_id}', None),
            ('GET', f'/custom/{skill_id}', None),
            ('GET', f'/{skill_id}/export', None),
            ('PUT', f'/{skill_id}', None),
            ('PUT', f'/custom/{skill_id}', {'name': 'Changed', 'desc': 'Own edit', 'instructions': 'Explain.', 'expected_revision': 1}),
            ('DELETE', f'/custom/{skill_id}?expected_revision=1', None),
        ]:
            with self.subTest(method=method, suffix=suffix):
                result = self.client.request(method, library + suffix, headers=self.reviewer_headers, json=payload)
                self.assertEqual(result.status_code, 404, result.text)
        self.assertEqual(self.client.put(library + '/' + skill_id, headers=self.operator_headers).status_code, 200)
        self.assertEqual(self.client.get(library + '/' + skill_id, headers=self.operator_headers).status_code, 200)
        self.assertNotIn(skill_id, [row['id'] for row in self.client.get(library, headers=self.reviewer_headers).json()])
        updated = self.client.put(library + '/custom/' + skill_id, headers=self.operator_headers,
            json={'name': 'Updated', 'desc': 'Own edit', 'instructions': 'Explain only.', 'expected_revision': 1})
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(self.client.delete(library + '/custom/' + skill_id + '?expected_revision=2',
            headers=self.operator_headers).status_code, 200)
        self.assertEqual(self.client.get(prefix + '/experts/me', headers=self.operator_headers).status_code, 403)
        self.assertEqual(self.client.get(prefix + '/experts', headers=self.operator_headers).status_code, 200)

    def test_operator_can_preview_skill_draft_without_saving_or_business_write(self):
        async def draft(*args):
            yield {'event': 'assistant_result', 'answer': '{"name":"Draft","desc":"Private draft","instructions":"Explain only."}'}
        with patch('app.assistant_service.run_agent_events', draft):
            result = self.client.post('/api/assistant/v1/workspace/skill-draft', headers=self.operator_headers,
                json={'requirement': 'Explain a document'})
        self.assertEqual(result.status_code, 200, result.text)
        library = self.client.get('/api/assistant/v1/skill-library', headers=self.operator_headers).json()
        self.assertFalse(any(row.get('is_custom') for row in library))

    def test_personal_rag_routes_forward_operator_identity_without_shared_privileges(self):
        app = FastAPI()
        app.include_router(rag_router)
        app.dependency_overrides[get_db] = self.client.app.dependency_overrides[get_db]
        response = Mock()
        response.json.return_value = {'documents': []}
        with TestClient(app) as client, patch('app.routers.assistant_rag._request', new=AsyncMock(return_value=response)) as upstream:
            read = client.get('/api/assistant/v1/rag/documents', headers=self.operator_headers)
            self.assertEqual(read.status_code, 200, read.text)
            upstream.assert_awaited_once_with('GET', '/api/v1/documents', user_id=self.operator_id)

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

