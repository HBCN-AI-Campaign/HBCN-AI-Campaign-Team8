"""Short, isolated persistence and continuation checks; no model/network calls."""
import asyncio
import json
import unittest
from unittest.mock import patch
import httpx

from app import models
from app.assistant_models import AssistantRun
from app.assistant_service import _persist_assistant_answer, _prepare_assistant_turn
from app.assistant_collaboration import admit_run, _finish_run, commit_run_event, execute_run
from app.assistant_schemas import AssistantChatIn
from tests import test_assistant_api as baseline


class PartialRecoveryTests(unittest.TestCase):
    def setUp(self):
        baseline.AssistantApiTests.setUp(self)
        with self.session_factory() as db:
            user = db.get(models.User, self.reviewer_id)
            room = models.AssistantSession(user_id=user.id, title='partial')
            db.add(room); db.commit(); db.refresh(room)
            self.room_id = room.id
            run, _ = admit_run(db, user, room, AssistantChatIn(content='question'))
            self.run_id = run.id

    def tearDown(self):
        baseline.AssistantApiTests.tearDown(self)

    def checkpoint(self, db):
        event = _persist_assistant_answer(db, self.reviewer_id, self.room_id, self.run_id,
            '已读取资料，结论尚未完成。[E1]', [], [{'id': 'E1', 'label': '真实文件', 'page': 4}], True, True)
        commit_run_event(db, db.get(AssistantRun, self.run_id), event)

    def test_hard_timeout_keeps_public_text_sources_and_next_question(self):
        with self.session_factory() as db:
            self.checkpoint(db)
            _finish_run(db, self.run_id, 'error', '本轮未完成')
        with self.session_factory() as db:
            saved = db.query(models.AssistantMessage).filter_by(role='assistant').one()
            self.assertEqual(saved.status, 'partial')
            self.assertIn('已读取资料', saved.content)
            self.assertEqual(saved.citations[0]['page'], 4)
            run = db.get(AssistantRun, self.run_id)
            self.assertEqual(run.status, 'error'); self.assertIsNone(run.active_session_id)
            with patch('app.assistant_rag_catalog.live_shared_catalog', return_value=[]), patch(
                'app.assistant_workspace.workspace_context', return_value=None):
                context = _prepare_assistant_turn(db, db.get(models.User, self.reviewer_id),
                    db.get(models.AssistantSession, self.room_id), '接着解释', None)[0]
            self.assertIn('已读取资料', context['conversation'][0]['content'])
            self.assertIn('真实文件', context['conversation'][0]['content'])

    def test_empty_failure_is_honest_not_completed(self):
        with self.session_factory() as db:
            _finish_run(db, self.run_id, 'error', True)
            saved = db.query(models.AssistantMessage).filter_by(role='assistant').one()
            self.assertIn('尚未取得', saved.content)
            self.assertEqual(saved.status, 'partial')
            self.assertEqual(saved.citations, [])

    def test_stop_preserves_existing_checkpoint_without_model(self):
        with self.session_factory() as db:
            self.checkpoint(db)
            _finish_run(db, self.run_id, 'cancelled')
            self.assertEqual(db.get(AssistantRun, self.run_id).status, 'cancelled')
            self.assertIn('已停止', db.query(models.AssistantMessage).filter_by(role='assistant').one().content)

    def test_success_replaces_checkpoint_once_and_completes(self):
        with self.session_factory() as db:
            self.checkpoint(db)
            event = _persist_assistant_answer(db, self.reviewer_id, self.room_id, self.run_id,
                '完整公开答复', [], [])
            commit_run_event(db, db.get(AssistantRun, self.run_id), event)
            self.assertEqual(db.query(models.AssistantMessage).filter_by(role='assistant').count(), 1)
            self.assertEqual(db.query(models.AssistantMessage).filter_by(role='assistant').one().content, '完整公开答复')
            self.assertEqual(db.get(AssistantRun, self.run_id).status, 'completed')

    def test_incomplete_final_does_not_mark_completed(self):
        with self.session_factory() as db:
            event = _persist_assistant_answer(db, self.reviewer_id, self.room_id, self.run_id,
                '已有结论，仍缺资料', [], [], True)
            commit_run_event(db, db.get(AssistantRun, self.run_id), event)
            self.assertEqual(db.get(AssistantRun, self.run_id).status, 'error')
            self.assertEqual(db.query(models.AssistantMessage).filter_by(role='assistant').one().status, 'partial')

    def test_later_sources_only_keeps_existing_public_answer(self):
        with self.session_factory() as db:
            self.checkpoint(db)
            event = _persist_assistant_answer(db, self.reviewer_id, self.room_id, self.run_id,
                '已取得以下来源，结论尚未整理完成：[E2]', [], [{'id': 'E2', 'page': 5}], True, True)
            commit_run_event(db, db.get(AssistantRun, self.run_id), event)
            message = db.query(models.AssistantMessage).filter_by(role='assistant').one()
            self.assertIn('已读取资料', message.content)
            self.assertEqual([c['id'] for c in message.citations], ['E1', 'E2'])

    def test_short_deadline_preserves_already_committed_checkpoint(self):
        async def stalled(*args, **kwargs):
            with self.session_factory() as db:
                self.checkpoint(db)
            await asyncio.sleep(10)
            yield {'event': 'never'}
        with patch('app.assistant_collaboration.run_remaining_seconds', return_value=.02), patch(
            'app.assistant_service.stream_assistant', stalled):
            asyncio.run(execute_run(self.session_factory, self.run_id, 'question', None))
        with self.session_factory() as db:
            self.assertEqual(db.get(AssistantRun, self.run_id).status, 'error')
            self.assertIn('已读取资料', db.query(models.AssistantMessage).filter_by(role='assistant').one().content)

    def test_early_success_uses_normal_atomic_completion(self):
        async def same_transaction(db, *args, **kwargs):
            yield _persist_assistant_answer(db, self.reviewer_id, self.room_id, self.run_id,
                '正常提前完成', [], [])
        with patch('app.assistant_service.stream_assistant', same_transaction):
            asyncio.run(execute_run(self.session_factory, self.run_id, 'question', None))
        with self.session_factory() as db:
            self.assertEqual(db.get(AssistantRun, self.run_id).status, 'completed')
            self.assertEqual(db.query(models.AssistantMessage).filter_by(role='assistant').one().status, 'completed')


class PartialWireTests(unittest.TestCase):
    def test_source_checkpoint_then_same_evidence_final_does_not_duplicate_ids(self):
        from app.assistant_service import run_agent_events
        hit = {'id': 'chunk', 'reference_id': 'E1', 'text': '真实原文', 'source': '制度',
               'document_id': 'doc', 'scope': 'law', 'page': 3}
        frames = [{'event': 'tool', 'tool': {'name': 'rag_search', 'status': 'completed'}},
                  {'event': 'assistant_checkpoint', 'answer': '', 'knowledge_evidence': [hit]},
                  {'event': 'assistant_result', 'answer': '已经取得依据。[E1]',
                   'incomplete': True, 'knowledge_evidence': [hit]}]
        def handler(request):
            if request.url.path == '/readyz':
                return httpx.Response(200, json={'status': 'ready', 'configured': True,
                    'assistant_protocol': 2, 'source_policies': ['auto', 'knowledge_only']})
            self.assertLessEqual(json.loads(request.content)['request_timeout_ms'], 3600000)
            return httpx.Response(200, text=''.join('data: '+json.dumps(x)+'\n\n' for x in frames))
        async def collect():
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            with patch('app.assistant_service.httpx.AsyncClient', return_value=client), patch(
                'app.assistant_service.settings.ASSISTANT_RUNTIME_URL', 'http://runtime'), patch(
                'app.assistant_service.settings.ASSISTANT_RUNTIME_TOKEN', 'fake'), patch(
                'app.assistant_knowledge_mode.settings.RAG_BASE_URL', 'http://rag'), patch(
                'app.assistant_knowledge_mode.settings.RAG_SERVICE_TOKEN', 'fake'):
                return [x async for x in run_agent_events('question',
                    {'source_policy': 'knowledge_only', 'knowledge_scope': 'law'})]
        events = asyncio.run(collect())
        checkpoint = next(x for x in events if x['event'] == 'assistant_checkpoint')
        self.assertIn('[E1]', checkpoint['answer'])
        self.assertEqual(checkpoint['citations'][0]['page'], 3)
        final = events[-1]
        self.assertEqual(final['answer'], '已经取得依据。[E1]')
        self.assertTrue(final['incomplete'])
        self.assertEqual(len(final['citations']), 1)


if __name__ == '__main__':
    unittest.main()
