"""Offline integration: private knowledge stays in unlinked, unshared rooms."""
import unittest
import asyncio
import json
from unittest.mock import patch

import httpx
from pydantic import SecretStr

from app.assistant_service import _rag_search, run_agent_events
from app.assistant_evidence import prepare_evidence, cited_sources
from app.assistant_readiness import ASSISTANT_PROTOCOL
from tests import test_assistant_api as fixture


class RagContextTests(unittest.TestCase):
    setUp = fixture.AssistantApiTests.setUp
    tearDown = fixture.AssistantApiTests.tearDown

    def test_context_is_server_derived_and_unlinked_room_cannot_become_shared(self):
        contexts = []
        async def fake_agent(message, context, instructions):
            contexts.append(context)
            yield {'event': 'assistant_result', 'answer': '已整理。', 'citations': []}
        with patch('app.assistant_service.run_agent_events', fake_agent):
            for task_code in (None, 'REVIEWER-ONLY'):
                room = self.client.post('/api/assistant/v1/sessions', headers=self.reviewer_headers,
                                        json={'task_code': task_code}).json()
                response = self.client.post(f"/api/assistant/v1/sessions/{room['id']}/messages/stream",
                                            headers=self.reviewer_headers, json={'content': '查一下材料'})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(contexts[-1]['rag_user_id'], self.reviewer_id if task_code is None else None)
                if task_code is None:
                    for suffix in ('messages/stream', 'runs'):
                        switched = self.client.post(f"/api/assistant/v1/sessions/{room['id']}/{suffix}",
                                                    headers=self.reviewer_headers,
                                                    json={'content': '绑定新任务', 'task_code': 'REVIEWER-ONLY'})
                        self.assertEqual(switched.status_code, 409)

    def test_personal_retrieval_and_citation_locators_survive_adapter(self):
        locators = {'document_id': 'private-doc-1', 'chunk_id': 'chunk-1',
                    'source_url': '/api/assistant/v1/rag/documents/private-doc-1/source',
                    'reader_url': '/api/assistant/v1/rag/documents/private-doc-1/content'}
        with patch('app.assistant_rag_scope.personal_settings.ASSISTANT_PERSONAL_RAG_BASE_URL', 'http://personal'), patch(
            'app.assistant_rag_scope.personal_settings.ASSISTANT_PERSONAL_RAG_TOKEN', SecretStr('test-token')), patch(
            'app.assistant_service.query_business_knowledge',
            return_value={'evidence': [{'content': '适用片段', 'document_name': '本人资料', 'page': 2, **locators}]},
        ) as retrieval:
            hits = _rag_search({'rag_user_id': self.reviewer_id}, '需要哪项资料')
        retrieval.assert_called_once_with('需要哪项资料', top_k=6, user_id=self.reviewer_id)
        prepared = prepare_evidence(hits, [])
        citations, valid = cited_sources('请核对片段 [E1]。', prepared, tool_used=True)
        self.assertTrue(valid)
        self.assertEqual(citations[0]['page'], 2)
        for key, value in locators.items():
            self.assertEqual(citations[0][key], value)

    def test_sdk_request_does_not_contain_user_context_and_keeps_reference_locators(self):
        submitted = []
        async def handler(request):
            if request.url.path == '/readyz':
                return httpx.Response(200, json={'status': 'ready', 'configured': True,
                                               'assistant_protocol': ASSISTANT_PROTOCOL})
            submitted.append(json.loads(request.content))
            events = [{'event': 'tool', 'tool': {'status': 'completed'}},
                      {'event': 'assistant_result', 'answer': '资料说明如此 [E1]。'}]
            return httpx.Response(200, text=''.join('data: ' + json.dumps(item) + '\n\n' for item in events))
        async def collect():
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            with patch('app.assistant_service.httpx.AsyncClient', return_value=client), patch(
                'app.assistant_service.sdk_configured', return_value=True,
            ), patch('app.assistant_service.settings.ASSISTANT_RUNTIME_URL', 'http://runtime'), patch(
                'app.assistant_service.settings.ASSISTANT_RUNTIME_TOKEN', 'test-runtime-token',
            ), patch('app.assistant_service._rag_search', return_value=[{
                'type': 'knowledge', 'id': 'c-1', 'source': '个人资料', 'text': '真实片段',
                'document_id': 'd-1', 'chunk_id': 'c-1',
                'source_url': '/api/assistant/v1/rag/documents/d-1/source',
                'reader_url': '/api/assistant/v1/rag/documents/d-1/content',
            }]):
                return [item async for item in run_agent_events('解释资料', {'rag_user_id': self.reviewer_id})]
        result = asyncio.run(collect())[-1]
        self.assertEqual(result['event'], 'assistant_result')
        self.assertNotIn('rag_user_id', submitted[0])
        self.assertNotIn('context', submitted[0])
        self.assertIn('具体制度名称、版本、条款和页码必须有本轮实际工具返回的原文支持', submitted[0]['instructions'])
        self.assertIn('只要求提取字段时，不额外附加没有本轮依据的审核条件或办理建议', submitted[0]['instructions'])
        self.assertIn('reader_url 和 source_url', submitted[0]['instructions'])
        self.assertEqual(submitted[0]['evidence'][0]['reader_url'], '/api/assistant/v1/rag/documents/d-1/content')
        self.assertEqual(result['citations'][0]['document_id'], 'd-1')
        self.assertEqual(result['citations'][0]['reader_url'], '/api/assistant/v1/rag/documents/d-1/content')
