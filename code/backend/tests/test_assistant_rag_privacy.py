import unittest

from app.assistant_models import AssistantEvent
from tests.test_assistant_collaboration import CollaborationTests


class RagPrivacyTests(unittest.TestCase):
    setUp = CollaborationTests.setUp
    tearDown = CollaborationTests.tearDown

    def test_personal_tool_access_prevents_automatic_history_sharing(self):
        with self.session_factory() as db:
            db.add(AssistantEvent(session_id=self.room, payload={'event': 'tool',
                'tool': {'name': 'rag_search', 'status': 'completed', 'personal_accessed': True}}))
            db.commit()
        response = self.client.post(self.base + '/members', headers=self.reviewer_headers,
                                    json={'user_id': self.expert_id})
        self.assertEqual(response.status_code, 409)
        self.assertIn('此会话含个人资料', response.text)
        self.assertEqual(self.client.get(self.base, headers=self.expert_headers).status_code, 404)

    def test_plain_private_conversation_can_still_be_shared(self):
        response = self.client.post(self.base + '/members', headers=self.reviewer_headers,
                                    json={'user_id': self.expert_id})
        self.assertEqual(response.status_code, 201, response.text)
