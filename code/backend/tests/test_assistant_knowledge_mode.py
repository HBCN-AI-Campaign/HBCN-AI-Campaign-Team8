"""Offline policy/API checks; no database outside temp SQLite, no live models."""
import asyncio
import json
import unittest
from unittest.mock import patch

import httpx
from pydantic import SecretStr, ValidationError

from app.assistant_knowledge_mode import knowledge_config, knowledge_evidence
from app.assistant_rag_scope import personal_settings
from app.assistant_schemas import AssistantChatIn
from app.assistant_service import run_agent_events
from app.assistant_collaboration import admit_run
from app import models
from tests import test_assistant_api as baseline

EVIDENCE = {'id': 'chunk-1', 'reference_id': 'E1', 'text': '只有满足条件才可办理',
            'source': '本地制度', 'document_id': 'doc-1', 'chunk_id': 'chunk-1', 'page': 2, 'scope': 'law'}


class KnowledgeModeTests(unittest.TestCase):
    def setUp(self):
        for target, value in [('app.assistant_service.settings.ASSISTANT_RUNTIME_URL', 'http://runtime'),
                              ('app.assistant_service.settings.ASSISTANT_RUNTIME_TOKEN', 'runtime-test'),
                              ('app.assistant_knowledge_mode.settings.RAG_BASE_URL', 'http://shared'),
                              ('app.assistant_knowledge_mode.settings.RAG_SERVICE_TOKEN', 'shared-test')]:
            p = patch(target, value); p.start(); self.addCleanup(p.stop)

    def invoke(self, *, evidence=None, answer='满足条件才可办理。[E1]', tool=True, failed=False):
        requests = []
        def handler(request):
            requests.append(request)
            if request.url.path == '/readyz':
                return httpx.Response(200, json={'status': 'ready', 'configured': True, 'assistant_protocol': 2,
                                                'source_policies': ['auto', 'knowledge_only']})
            data = json.loads(request.content)
            self.assertEqual(data['source_policy'], 'knowledge_only')
            self.assertEqual(data['knowledge']['scope'], 'law')
            self.assertEqual(data['evidence'], [])
            events = ([{'event': 'tool', 'tool': {'name': 'rag_search', 'status': 'completed'}}] if tool else [])
            events.append({'event': 'assistant_result', 'answer': answer,
                           'knowledge_evidence': [EVIDENCE] if evidence is None else evidence, 'knowledge_failed': failed})
            return httpx.Response(200, text=''.join('data: ' + json.dumps(e) + '\n\n' for e in events))
        async def collect():
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            with patch('app.assistant_service.httpx.AsyncClient', return_value=client), patch('app.assistant_service._rag_search') as old:
                result = [e async for e in run_agent_events('本轮问题', {'source_policy': 'knowledge_only', 'knowledge_scope': 'law',
                    'conversation': [{'role': 'assistant', 'content': '历史联网内容'}]})]
                old.assert_not_called()
                return result
        events = asyncio.run(collect())
        self.assertEqual(len(requests), 2)  # readiness + same SDK; no second RAG agent
        return events[-1]

    def test_sdk_result_resolves_current_citation_to_authorized_reader(self):
        result = self.invoke()
        self.assertEqual(result['answer'], '满足条件才可办理。[E1]')
        self.assertEqual(result['citations'][0]['reader_url'], '/api/assistant/v1/rag/library/documents/doc-1/content?chunk_id=chunk-1')

    def test_auto_chat_keeps_existing_citation_and_adds_retrieved_source_from_same_library(self):
        original = {'type': 'document', 'id': 'task-doc', 'text': '本笔金额', 'source': '申请书', 'page': 1}
        for user_id in (None, 41):
            seen = []
            def handler(request):
                if request.url.path == '/readyz':
                    return httpx.Response(200, json={'status': 'ready', 'configured': True, 'assistant_protocol': 2})
                data = json.loads(request.content)
                seen.append(data)
                self.assertEqual(data['source_policy'], 'auto')
                self.assertEqual(data['evidence'][0]['reference_id'], 'E1')
                expected = 'personal' if user_id else 'shared'
                self.assertEqual(data['knowledge']['library'], expected)
                self.assertEqual(data['knowledge']['scope'], 'law')
                events = [{'event': 'tool', 'tool': {'name': 'rag_search', 'status': 'completed', 'result_count': 1}},
                          {'event': 'assistant_result', 'answer': '本笔金额见 [E1]，制度要求见 [E2]。',
                           'knowledge_evidence': [{**EVIDENCE, 'reference_id': 'E2'}]}]
                return httpx.Response(200, text=''.join('data: '+json.dumps(e)+'\n\n' for e in events))
            async def collect():
                with patch('app.assistant_service.httpx.AsyncClient', return_value=httpx.AsyncClient(transport=httpx.MockTransport(handler))), \
                     patch('app.assistant_service._rag_search', return_value=[original]), \
                     patch.object(personal_settings, 'ASSISTANT_PERSONAL_RAG_BASE_URL', 'http://personal'), \
                     patch.object(personal_settings, 'ASSISTANT_PERSONAL_RAG_TOKEN', SecretStr('fixture')):
                    return [e async for e in run_agent_events('追问', {'rag_user_id': user_id, 'knowledge_scope': 'law'})]
            result = asyncio.run(collect())[-1]
            self.assertTrue(result['answer'])
            self.assertEqual([c['reference_id'] for c in result['citations']], ['E1', 'E2'])
            self.assertEqual(result['citations'][0]['source'], '申请书')
            root = '/api/assistant/v1/rag/' + ('' if user_id else 'library/')
            self.assertEqual(result['citations'][1]['reader_url'], root+'documents/doc-1/content?chunk_id=chunk-1')
            self.assertEqual(len(seen), 1)

    def test_empty_failed_unsearched_and_unreferenced_results_cannot_be_positive_answers(self):
        for kwargs, expected in [({'evidence': [], 'answer': '凭记忆可以办理'}, '未查到'),
                                 ({'evidence': [], 'failed': True}, '未完成'),
                                 ({'tool': False}, '未完成'),
                                 ({'answer': '凭记忆可以办理'}, '未形成带有效原文引用')]:
            with self.subTest(kwargs=kwargs):
                result = self.invoke(**kwargs)
                self.assertIn(expected, result['answer'])
                self.assertEqual(result['citations'], [])

    def test_fabricated_or_historical_reference_is_rejected(self):
        self.assertIsNone(self.invoke(answer='历史结论 [E9]')['answer'])

    def test_wrong_scope_is_rejected_and_model_urls_are_not_reused(self):
        config = knowledge_config({'knowledge_scope': 'law'})
        with self.assertRaises(ValueError):
            knowledge_evidence([{**EVIDENCE, 'scope': 'project_design'}], config)
        result = knowledge_evidence([{**EVIDENCE, 'source_url': 'https://untrusted.test'}], config)
        self.assertNotIn('untrusted', result[0]['source_url'])

    def test_personal_identity_is_backend_owned_and_never_falls_back(self):
        with patch.object(personal_settings, 'ASSISTANT_PERSONAL_RAG_BASE_URL', 'http://personal'), patch.object(
            personal_settings, 'ASSISTANT_PERSONAL_RAG_TOKEN', SecretStr('private-token')):
            a = knowledge_config({'rag_user_id': 41, 'knowledge_scope': 'law'})
            b = knowledge_config({'rag_user_id': 42, 'knowledge_scope': 'law'})
            self.assertNotEqual(a['headers']['X-RAG-Namespace'], b['headers']['X-RAG-Namespace'])
            self.assertEqual(a['library'], 'personal')
            item = knowledge_evidence([EVIDENCE], a)[0]
            self.assertNotIn('/library/', item['reader_url'])
        with patch.object(personal_settings, 'ASSISTANT_PERSONAL_RAG_BASE_URL', ''):
            with self.assertRaises(ValueError): knowledge_config({'rag_user_id': 41})

    def test_invalid_policy_and_scope_fail_request_validation(self):
        for extra in [{'source_policy': 'web_only'}, {'knowledge_scope': 'task_documents'}]:
            with self.assertRaises(ValidationError): AssistantChatIn(content='问题', **extra)

    def test_old_runtime_cannot_silently_run_knowledge_request_with_unrestricted_tools(self):
        seen = []
        def handler(request):
            seen.append(request.url.path)
            return httpx.Response(200, json={'status': 'ready', 'configured': True, 'assistant_protocol': 2})
        async def collect():
            with patch('app.assistant_service.httpx.AsyncClient', return_value=httpx.AsyncClient(transport=httpx.MockTransport(handler))):
                return [e async for e in run_agent_events('只查知识库', {'source_policy': 'knowledge_only'})]
        result = asyncio.run(collect())
        self.assertEqual(seen, ['/readyz'])
        self.assertIn('尚未加载只查知识库模式', result[0]['message'])
        self.assertIsNone(result[-1]['answer'])


class SameConversationTests(unittest.TestCase):
    def setUp(self): baseline.AssistantApiTests.setUp(self)
    def tearDown(self): baseline.AssistantApiTests.tearDown(self)

    def test_three_turns_reuse_room_keep_history_and_apply_only_current_policy(self):
        room = self.client.post('/api/assistant/sessions', headers=self.reviewer_headers, json={}).json()['id']
        seen = []
        async def sdk(message, context, instructions):
            seen.append((context, instructions))
            yield {'event': 'assistant_result', 'answer': '该轮已完成', 'citations': []}
        with patch('app.assistant_service.run_agent_events', sdk):
            for index, policy in enumerate(['auto', 'knowledge_only', 'auto']):
                response = self.client.post(f'/api/assistant/sessions/{room}/messages/stream', headers=self.reviewer_headers,
                    json={'content': f'问题{index}', 'source_policy': policy, 'knowledge_scope': 'law'})
                self.assertIn('message_end', response.text)
        self.assertEqual([c['source_policy'] for c, _ in seen], ['auto', 'knowledge_only', 'auto'])
        self.assertEqual([len(c['conversation']) for c, _ in seen], [0, 2, 4])
        self.assertIn('不得联网', seen[1][1])
        self.assertEqual(seen[1][0]['documents'], [])
        room_data = self.client.get(f'/api/assistant/sessions/{room}', headers=self.reviewer_headers).json()
        self.assertEqual(len(room_data['messages']), 6)

    def test_idempotency_key_cannot_be_reused_for_another_mode_or_scope(self):
        room = self.client.post('/api/assistant/sessions', headers=self.reviewer_headers, json={}).json()['id']
        with self.session_factory() as db:
            user, session = db.get(models.User, self.reviewer_id), db.get(models.AssistantSession, room)
            admit_run(db, user, session, AssistantChatIn(content='问题', client_message_id='same-request'))
            from fastapi import HTTPException
            for extra in [{'source_policy': 'knowledge_only'}, {'knowledge_scope': 'law'}]:
                with self.assertRaises(HTTPException) as error:
                    admit_run(db, user, session, AssistantChatIn(content='问题', client_message_id='same-request', **extra))
                self.assertEqual(error.exception.status_code, 409)
