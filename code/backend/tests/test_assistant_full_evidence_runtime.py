"""Preview-to-full-reader runtime handoff; all HTTP and model output are offline."""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from app import models
from app.assistant_service import _prepare_assistant_turn, run_agent_events


class FullEvidenceRuntimeTests(unittest.TestCase):
    def collect(self, reader_protocol):
        captured = {}

        def handle(request):
            if request.url.path == '/readyz':
                return httpx.Response(200, json={'configured': True, 'status': 'ready',
                    'assistant_protocol': 2, 'workspace_protocol': 1,
                    'business_reader_protocol': reader_protocol, 'request_timeout_ms': 120000})
            captured.update(json.loads(request.content))
            captured['transport_timeout'] = request.extensions['timeout']['read']
            return httpx.Response(200, text='data: ' + json.dumps({
                'event': 'assistant_result', 'answer': '本轮已读取指定记录。'}) + '\n\n')

        async def collect_events():
            client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
            def client_factory(**kwargs):
                captured['trust_env'] = kwargs.get('trust_env', True)
                return client
            with patch('app.assistant_service.httpx.AsyncClient', side_effect=client_factory), \
                 patch('app.assistant_service.sdk_configured', return_value=True), \
                 patch('app.assistant_service.settings.ASSISTANT_RUNTIME_URL', 'http://offline'), \
                 patch('app.assistant_service.settings.ASSISTANT_RUNTIME_TOKEN', 'offline-token'), \
                 patch('app.assistant_service._rag_search', return_value=[]) as eager_rag:
                events = [event async for event in run_agent_events('请说明本案全部审核情况', {
                    'documents': [{'doc_code': f'D{i}', 'fields': {}} for i in range(7)],
                    'results': [{'rule_id': f'R{i}'} for i in range(24)],
                    'workspace': {'url': 'http://offline/execute', 'token': 'offline-token',
                                  'files': [], 'task_code': 'SYNTHETIC-TASK'}})]
                captured['eager_rag_calls'] = eager_rag.call_count
                return events
        return asyncio.run(collect_events()), captured

    def test_task_without_attachments_uses_full_reader_and_labels_preview_as_preview(self):
        events, payload = self.collect(1)
        self.assertEqual(payload['workspace']['files'], [])
        self.assertEqual(payload['workspace']['task_code'], 'SYNTHETIC-TASK')
        self.assertIn('read_business', payload['instructions'])
        self.assertIn('历史批次', payload['instructions'])
        self.assertEqual(payload['eager_rag_calls'], 0)
        self.assertTrue(any(item.get('step', {}).get('key') == 'business-reader-ready' for item in events))
        self.assertFalse(any('请缩小问题范围或人工复核遗漏项' in item.get('step', {}).get('detail', '')
                             for item in events))

    def test_old_runtime_does_not_claim_that_full_task_reading_is_available(self):
        events, payload = self.collect(None)
        self.assertIn('不能声称已读取全部材料', payload['instructions'])
        self.assertTrue(any(item.get('step', {}).get('key') == 'business-reader-unavailable' for item in events))
        self.assertFalse(any(item.get('step', {}).get('key') == 'business-reader-ready' for item in events))

    def test_internal_runtime_bypasses_system_proxy_and_uses_runtime_budget(self):
        _, payload = self.collect(1)
        self.assertFalse(payload['trust_env'])
        self.assertEqual(payload['transport_timeout'], 125.0)

    def test_task_with_full_reader_does_not_download_the_complete_preview(self):
        task = SimpleNamespace(task_code='SYNTHETIC-TASK', borrower='Synthetic',
                               drawdown_currency='USD', drawdown_amount=None, status='pending')
        session = SimpleNamespace(id=2, user_id=1, task_code=task.task_code,
                                  title='QA', messages=[])
        user = SimpleNamespace(id=1, role=models.Role.OPERATOR, display_name='Synthetic')
        def lightweight_only(value, *args):
            self.assertIsNone(value, 'must use the reader instead of loading full documents/findings')
            return {'task': None, 'documents': [], 'results': [], 'citations': []}
        with patch('app.assistant_service.task_for_user', return_value=task), \
             patch('app.assistant_service.task_context', side_effect=lightweight_only), \
             patch('app.assistant_workspace.workspace_context', return_value={'task_code': task.task_code}), \
             patch('app.assistant_collaboration.is_shared', return_value=False), \
             patch('app.assistant_consultation.consultation_request', return_value={}), \
             patch('app.assistant_service.get_skill_for_user', return_value=None):
            context, instructions, *_ = _prepare_assistant_turn(Mock(), user, session, '请解释', task.task_code)
        self.assertEqual(context['documents'], [])
        self.assertEqual(context['results'], [])
        self.assertEqual(context['task']['task_code'], task.task_code)
        self.assertIn('尚不是已读取的原文', instructions)
        self.assertIn('document_text', instructions)


if __name__ == '__main__':
    unittest.main()
