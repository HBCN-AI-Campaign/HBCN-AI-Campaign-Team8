import asyncio
import time
import unittest
from unittest.mock import patch

from app import models
from app.assistant_collaboration import admit_run
from app.assistant_models import AssistantAudit, AssistantEvent, AssistantRun
from app.assistant_schemas import AssistantChatIn
from app.security import create_access_token
from tests import test_assistant_api as baseline


class CollaborationTests(unittest.TestCase):
    """Two real JWT principals, real DB/API; only the external model is mocked."""
    def setUp(self):
        baseline.AssistantApiTests.setUp(self)
        with self.session_factory() as db:
            expert = models.User(username="expert-test", display_name="单证同事", hashed_password="unused", role=models.Role.REVIEWER)
            outsider = models.User(username="outsider-test", display_name="未邀请同事", hashed_password="unused", role=models.Role.REVIEWER)
            db.add_all([expert, outsider]); db.commit()
            self.expert_id, self.outsider_id = expert.id, outsider.id
        self.expert_headers = {"Authorization": f"Bearer {create_access_token('expert-test', 'reviewer')}"}
        self.outsider_headers = {"Authorization": f"Bearer {create_access_token('outsider-test', 'reviewer')}"}
        self.room = self.client.post('/api/assistant/sessions', headers=self.reviewer_headers,
                                     json={"title": "协作测试", "task_code": "REVIEWER-ONLY"}).json()['id']
        self.base = f'/api/assistant/sessions/{self.room}'

    def tearDown(self):
        baseline.AssistantApiTests.tearDown(self)

    def invite(self):
        result = self.client.post(self.base + '/members', headers=self.reviewer_headers, json={"user_id": self.expert_id})
        self.assertEqual(result.status_code, 201, result.text)

    def test_shared_room_rechecks_membership_and_revocation(self):
        for suffix in ('', '/members', '/events'):
            self.assertEqual(self.client.get(self.base + suffix, headers=self.expert_headers).status_code, 404)
        self.invite()
        room = self.client.get(self.base, headers=self.expert_headers).json()
        self.assertTrue(room['shared']); self.assertFalse(room['can_manage'])
        self.assertIn(self.room, [row['id'] for row in self.client.get('/api/assistant/sessions', headers=self.expert_headers).json()])
        self.assertEqual(self.client.get(self.base, headers=self.outsider_headers).status_code, 404)
        self.assertEqual(self.client.delete(self.base, headers=self.expert_headers).status_code, 403)
        self.assertEqual(self.client.delete(self.base + f'/members/{self.expert_id}', headers=self.reviewer_headers).status_code, 200)
        for suffix in ('', '/members', '/events'):
            self.assertEqual(self.client.get(self.base + suffix, headers=self.expert_headers).status_code, 404)
        audit = self.client.get(self.base + '/audit', headers=self.reviewer_headers).json()
        self.assertEqual([row['action'] for row in reversed(audit)], ['member_invited', 'member_revoked'])

    def test_membership_events_survive_refresh_without_fabricating_legacy_events(self):
        with self.session_factory() as db:
            db.add(AssistantEvent(session_id=self.room, payload={'event': 'members_changed'}))
            db.commit()
        self.invite()
        joined_room = self.client.get(self.base, headers=self.expert_headers).json()
        joined = joined_room['membership_events']
        self.assertEqual(len(joined), 1)
        self.assertEqual(joined[0]['subject_name'], '单证同事')
        self.assertEqual(joined[0]['subject_id'], self.expert_id)
        self.assertEqual(joined[0]['actor_id'], self.reviewer_id)
        self.assertEqual(joined[0]['action'], 'joined')
        self.assertTrue(joined[0]['created_at'].endswith('Z'))
        self.client.delete(self.base + f'/members/{self.expert_id}', headers=self.reviewer_headers)
        refreshed = self.client.get(self.base, headers=self.reviewer_headers).json()
        self.assertEqual([item['action'] for item in refreshed['membership_events']], ['joined', 'removed'])
        self.assertTrue(all(item['id'] <= refreshed['event_cursor'] for item in refreshed['membership_events']))
        self.assertEqual(self.client.get(self.base, headers=self.expert_headers).status_code, 404)

    def test_experts_use_real_profiles_and_reviewer_permissions(self):
        self.assertEqual(self.client.get('/api/assistant/experts', headers=self.operator_headers).status_code, 200)
        self.client.put('/api/assistant/experts/me', headers=self.expert_headers,
                        json={"specialty": "国际单证", "bio": "核验贸易材料", "tags": ["提单", "贸易融资"]})
        people = self.client.get('/api/assistant/experts', params={"session_id": self.room, "q": "提单"}, headers=self.reviewer_headers).json()
        self.assertEqual(len(people), 1)
        self.assertEqual(people[0]['user_id'], self.expert_id)
        self.assertEqual(people[0]['bio'], '核验贸易材料')
        result = self.client.post(self.base + '/members', headers=self.reviewer_headers, json={"user_id": self.operator_id})
        self.assertEqual(result.status_code, 404)

    def test_operator_can_use_own_skills_but_not_expert_profile_or_another_users_room(self):
        library = self.client.get('/api/assistant/skill-library', headers=self.operator_headers)
        self.assertEqual(library.status_code, 200)
        skill_id = next(item['id'] for item in library.json() if not item['is_custom'])
        self.assertEqual(self.client.put('/api/assistant/skill-library/' + skill_id, headers=self.operator_headers).status_code, 200)
        operations = [
            ('GET', '/api/assistant/experts/me', None),
            ('GET', self.base + '/members', None),
            ('GET', self.base + '/events', None),
            ('POST', self.base + '/messages', {'content': '经办人讨论'}),
            ('POST', self.base + '/runs', {'content': '经办人提问'}),
            ('POST', self.base + '/messages/stream', {'content': '经办人提问'}),
        ]
        with patch('app.assistant_service.run_agent_events') as model:
            for method, path, payload in operations:
                with self.subTest(method=method, path=path):
                    result = self.client.request(method, path, headers=self.operator_headers, json=payload)
                    self.assertEqual(result.status_code, 403 if '/experts/me' in path else 404)
            model.assert_not_called()

    def test_self_profile_is_independent_of_directory_limit_and_current_search(self):
        from app.assistant_models import AssistantExpertProfile
        with self.session_factory() as db:
            db.add_all([models.User(username=f'directory-{index}', display_name=f'同事{index}',
                                   hashed_password='unused', role=models.Role.REVIEWER) for index in range(55)])
            target = models.User(username='last-specialist', display_name='目录末尾专家',
                                 hashed_password='unused', role=models.Role.REVIEWER)
            db.add(target); db.flush()
            db.add(AssistantExpertProfile(user_id=target.id, specialty='航运单证', bio='真实本人资料', tags=['海运复核']))
            db.commit()
        jwt = {'Authorization': 'Bearer ' + create_access_token('last-specialist', 'reviewer')}
        prefix = '/api/assistant/v1'
        self.assertEqual(self.client.get(prefix + '/experts/me').status_code, 401)
        empty = self.client.get(prefix + '/experts/me', headers=self.expert_headers)
        self.assertEqual(empty.json(), {'specialty': '', 'bio': '', 'tags': []})
        directory = self.client.get(prefix + '/experts', headers=jwt).json()
        self.assertEqual(len(directory), 50)
        self.assertFalse(any(row['is_self'] for row in directory))
        found = self.client.get(prefix + '/experts', params={'session_id': self.room, 'q': '海运复核'},
                                headers=self.reviewer_headers).json()
        self.assertEqual([row['name'] for row in found], ['目录末尾专家'])
        own = self.client.get(prefix + '/experts/me', headers=jwt)
        self.assertEqual(own.json(), {'specialty': '航运单证', 'bio': '真实本人资料', 'tags': ['海运复核']})
        self.client.put(prefix + '/experts/me', headers=self.expert_headers,
                        json={'specialty': '别人的方向', 'bio': '别人的资料', 'tags': []})
        self.assertEqual(self.client.get(prefix + '/experts/me', headers=jwt).json(), own.json())
        with self.session_factory() as db:
            person = db.query(models.User).filter_by(username='last-specialist').one()
            person.role = models.Role.OPERATOR
            db.commit()
        self.assertEqual(self.client.get(prefix + '/experts/me', headers=jwt).status_code, 403)

    def test_discussion_keeps_author_and_never_calls_model(self):
        self.invite()
        with patch('app.assistant_service.run_agent_events') as model:
            result = self.client.post(self.base + '/messages', headers=self.expert_headers, json={"content": "请先复核提单收货人", "author_id": self.reviewer_id})
            self.assertEqual(result.status_code, 201, result.text)
            self.assertEqual(result.json()['author_id'], self.expert_id)
            self.assertEqual(result.json()['author_name'], '单证同事')
            model.assert_not_called()
        history = self.client.get(self.base, headers=self.reviewer_headers).json()
        self.assertEqual(history['messages'][0]['author_id'], self.expert_id)
        page = self.client.get(self.base + '/events', headers=self.expert_headers).json()
        self.assertTrue(any(event['event'] == 'discussion' for event in page['events']))
        empty = self.client.get(self.base + '/events', params={"after_id": page['cursor']}, headers=self.expert_headers).json()
        self.assertEqual(empty['events'], [])

    def test_invite_requires_task_and_owner(self):
        private = self.client.post('/api/assistant/sessions', headers=self.reviewer_headers, json={}).json()['id']
        self.assertEqual(self.client.post(f'/api/assistant/sessions/{private}/members', headers=self.reviewer_headers, json={"user_id": self.expert_id}).status_code, 409)
        self.invite()
        self.assertEqual(self.client.post(self.base + '/members', headers=self.expert_headers, json={"user_id": self.outsider_id}).status_code, 403)

    def test_database_admission_is_idempotent_and_one_run_per_room(self):
        with self.session_factory() as db:
            user = db.get(models.User, self.reviewer_id)
            room = db.get(models.AssistantSession, self.room)
            payload = AssistantChatIn(content="核验主体", client_message_id="retry-key-001")
            first, created = admit_run(db, user, room, payload)
            self.assertTrue(created)
            duplicate, created = admit_run(db, user, room, payload)
            self.assertFalse(created); self.assertEqual(first.id, duplicate.id)
            from fastapi import HTTPException
            with self.assertRaises(HTTPException) as same_key:
                admit_run(db, user, room, AssistantChatIn(content="不同问题", client_message_id="retry-key-001"))
            self.assertEqual(same_key.exception.status_code, 409)
            with self.assertRaises(HTTPException) as busy:
                admit_run(db, user, room, AssistantChatIn(content="新问题", client_message_id="retry-key-002"))
            self.assertEqual(busy.exception.status_code, 409)

    def test_legacy_stream_owns_database_session_through_response(self):
        # Match production SessionLocal. An admission commit expires ORM state,
        # and FastAPI may close the HTTP dependency before consuming the SSE body.
        self.session_factory.configure(expire_on_commit=True)
        async def final(*args, **kwargs):
            yield {"event": "assistant_result", "answer": "请由有权限的审核人员确认结论。", "citations": []}
        with patch('app.assistant_service.run_agent_events', final):
            response = self.client.post(self.base + '/messages/stream', headers=self.reviewer_headers,
                                        json={"content": "解释关联任务", "task_code": "REVIEWER-ONLY"})
        self.assertIn('event: message_end', response.text)
        history = self.client.get(self.base, headers=self.reviewer_headers).json()
        self.assertEqual([row['role'] for row in history['messages']], ['user', 'assistant'])
        self.assertIsNone(history['active_run'])

    def test_background_run_is_shared_and_retry_does_not_call_model_twice(self):
        self.invite()
        calls = []
        async def fake_events(*args, **kwargs):
            calls.append(args)
            yield {"event": "step", "step": {"key": "review", "label": "核对授权材料", "status": "running"}}
            await asyncio.sleep(.05)
            yield {"event": "assistant_result", "answer": "请审核人员确认主体依据。", "citations": []}
        with self.client, patch('app.assistant_service.run_agent_events', fake_events):
            payload = {"content": "核验主体", "client_message_id": "client-retry-001"}
            response = self.client.post(self.base + '/runs', headers=self.expert_headers, json=payload)
            self.assertEqual(response.status_code, 202, response.text)
            run_id = response.json()['id']
            for _ in range(40):
                page = self.client.get(self.base + '/events', headers=self.reviewer_headers).json()
                if any(event['event'] == 'run_end' for event in page['events']): break
                time.sleep(.02)
            self.assertTrue(any(event['event'] == 'message_end' for event in page['events']), page)
            self.assertEqual(self.client.post(self.base + '/runs', headers=self.expert_headers, json=payload).json()['id'], run_id)
            self.assertEqual(len(calls), 1)
            room = self.client.get(self.base, headers=self.expert_headers).json()
            self.assertEqual(room['messages'][0]['author_id'], self.expert_id)
            self.assertEqual(room['messages'][-1]['author_name'], '慧眼助手')
            self.assertIsNone(room['active_run'])

    def test_cancelled_run_cannot_commit_a_completed_answer(self):
        async def cancelled_before_final(*args, **kwargs):
            with self.session_factory() as db:
                run = db.query(AssistantRun).filter_by(active_session_id=self.room).one()
                run.status = 'cancelled'
                db.commit()
            yield {"event": "assistant_result", "answer": "请由有权限的审核人员确认结论。", "citations": []}
        with patch('app.assistant_service.run_agent_events', cancelled_before_final):
            response = self.client.post(self.base + '/messages/stream', headers=self.reviewer_headers,
                                        json={"content": "取消同时模型返回"})
        self.assertNotIn('event: message_end', response.text)
        history = self.client.get(self.base, headers=self.reviewer_headers).json()
        self.assertEqual([row['role'] for row in history['messages']], ['user'])
        self.assertIsNone(history['active_run'])

    def test_private_run_cannot_publish_answer_after_actor_is_deactivated(self):
        async def downgraded_before_final(*args, **kwargs):
            with self.session_factory() as db:
                user = db.get(models.User, self.reviewer_id)
                user.is_active = False
                db.commit()
            yield {'event': 'assistant_result', 'answer': '权限撤销后不可见的答复', 'citations': []}
        with patch('app.assistant_service.run_agent_events', downgraded_before_final):
            response = self.client.post(self.base + '/messages/stream', headers=self.reviewer_headers,
                                        json={'content': '生成期间停用用户'})
        self.assertNotIn('权限撤销后不可见的答复', response.text)
        self.assertNotIn('event: message_end', response.text)
        with self.session_factory() as db:
            self.assertEqual(db.query(models.AssistantMessage).filter_by(session_id=self.room, role='assistant').count(), 0)
            self.assertIsNone(db.query(AssistantRun).filter_by(active_session_id=self.room).first())

    def test_inactive_invited_user_loses_access(self):
        self.invite()
        with self.session_factory() as db:
            user = db.get(models.User, self.expert_id); user.is_active = False; db.commit()
        self.assertEqual(self.client.get(self.base, headers=self.expert_headers).status_code, 401)

    def test_shared_room_cannot_switch_task_or_use_legacy_stream(self):
        self.invite()
        self.assertEqual(self.client.post(self.base + '/runs', headers=self.expert_headers,
            json={"content": "test", "task_code": "OTHER-TASK"}).status_code, 409)
        self.assertEqual(self.client.post(self.base + '/messages/stream', headers=self.expert_headers,
            json={"content": "test"}).status_code, 409)

    def test_run_cancellation_and_busy_requests_are_authorized(self):
        self.invite()
        async def waiting(*args, **kwargs):
            yield {"event": "step", "step": {"key": "wait", "label": "正在查询模型", "status": "running"}}
            await asyncio.sleep(30)
        with self.client, patch('app.assistant_service.run_agent_events', waiting):
            result = self.client.post(self.base + '/runs', headers=self.expert_headers, json={"content": "核对材料"})
            run_id = result.json()['id']
            self.assertEqual(self.client.post(self.base + '/runs', headers=self.reviewer_headers, json={"content": "并发问题"}).status_code, 409)
            self.assertEqual(self.client.post(self.base + f'/runs/{run_id}/cancel', headers=self.outsider_headers).status_code, 404)
            self.assertEqual(self.client.post(self.base + f'/runs/{run_id}/cancel', headers=self.reviewer_headers).status_code, 200)
            for _ in range(30):
                page = self.client.get(self.base + '/events', headers=self.expert_headers).json()
                if not page['active_run']: break
                time.sleep(.02)
            self.assertIsNone(page['active_run'])
            self.assertTrue(any(event['event'] == 'run_end' and event['status'] == 'cancelled' for event in page['events']))

    def test_task_deleted_after_invitation_blocks_history(self):
        self.invite()
        with self.session_factory() as db:
            task = db.query(models.ReviewTask).filter_by(task_code='REVIEWER-ONLY').one()
            db.delete(task); db.commit()
        for headers in (self.expert_headers, self.reviewer_headers):
            self.assertEqual(self.client.get(self.base, headers=headers).status_code, 404)

    def test_revoking_active_initiator_stops_run_and_releases_room(self):
        self.invite()
        async def waiting(*args, **kwargs):
            yield {"event": "step", "step": {"key": "wait", "label": "查询模型", "status": "running"}}
            await asyncio.sleep(30)
        with self.client, patch('app.assistant_service.run_agent_events', waiting):
            run = self.client.post(self.base + '/runs', headers=self.expert_headers,
                                   json={"content": "核验合同"}).json()
            self.assertEqual(self.client.delete(self.base + f'/members/{self.expert_id}',
                                              headers=self.reviewer_headers).status_code, 200)
            for _ in range(30):
                page = self.client.get(self.base + '/events', headers=self.reviewer_headers).json()
                if page['active_run'] is None: break
                time.sleep(.02)
            self.assertIsNone(page['active_run'])
            self.assertTrue(any(event['event'] == 'run_end' and event['run_id'] == run['id']
                                and event['status'] == 'cancelled' for event in page['events']))
            self.assertEqual(self.client.get(self.base + '/events', headers=self.expert_headers).status_code, 404)

    def test_event_page_cannot_hide_terminal_event_when_worker_finishes_between_reads(self):
        from sqlalchemy.orm import Query
        from app.assistant_collaboration import _finish_run

        with patch('app.routers.assistant_collaboration.launch_run'):
            response = self.client.post(self.base + '/runs', headers=self.reviewer_headers,
                                        json={'content': '核验事件快照'})
        self.assertEqual(response.status_code, 202)
        run_id = response.json()['id']
        original_all = Query.all
        interleaved = []

        def finish_after_events_read(query):
            rows = original_all(query)
            if not interleaved and query.column_descriptions[0]['entity'] is AssistantEvent:
                interleaved.append(True)
                with self.session_factory() as worker_db:
                    _finish_run(worker_db, run_id, 'cancelled')
            return rows

        with patch.object(Query, 'all', finish_after_events_read):
            page = self.client.get(self.base + '/events', headers=self.reviewer_headers).json()
        self.assertEqual(interleaved, [True])
        terminal_events = [row for row in page['events']
                           if row['event'] == 'run_end' and row['run_id'] == run_id]
        self.assertTrue(page['active_run'] is not None or terminal_events, page)
        replay = self.client.get(self.base + '/events', params={'after_id': page['cursor']},
                                 headers=self.reviewer_headers).json()
        self.assertIsNone(replay['active_run'])
        self.assertEqual([row['status'] for row in replay['events']
                          if row['event'] == 'run_end' and row['run_id'] == run_id], ['cancelled'])

    def test_deactivated_owner_cannot_list_or_read_shared_history(self):
        self.invite()
        with self.session_factory() as db:
            owner = db.get(models.User, self.reviewer_id)
            owner.is_active = False
            db.commit()
        self.assertEqual(self.client.get(self.base, headers=self.reviewer_headers).status_code, 401)
        listed = self.client.get('/api/assistant/sessions', headers=self.reviewer_headers)
        self.assertEqual(listed.status_code, 401)

    def test_legacy_rows_have_owner_attribution_and_shared_delete_cleans_tables(self):
        with self.session_factory() as db:
            db.add(models.AssistantMessage(session_id=self.room, role='user', content='旧消息')); db.commit()
        self.invite()
        room = self.client.get(self.base, headers=self.expert_headers).json()
        self.assertEqual(room['messages'][0]['author_id'], self.reviewer_id)
        self.assertEqual(self.client.delete(self.base, headers=self.reviewer_headers).status_code, 200)
        with self.session_factory() as db:
            self.assertEqual(db.query(AssistantEvent).filter_by(session_id=self.room).count(), 0)
            self.assertEqual(db.query(AssistantAudit).filter_by(session_id=self.room).count(), 0)

    def test_one_hour_deadline_and_timeout_survive_refresh(self):
        from datetime import datetime, timedelta, timezone
        from app.assistant_collaboration import execute_run, run_remaining_seconds
        from app.assistant_contract import (ASSISTANT_RUN_TIMEOUT_SECONDS,
            ASSISTANT_RUN_EXPIRY_SECONDS, ASSISTANT_CLIENT_WAIT_SECONDS)
        self.assertEqual((ASSISTANT_RUN_TIMEOUT_SECONDS, ASSISTANT_RUN_EXPIRY_SECONDS,
                          ASSISTANT_CLIENT_WAIT_SECONDS), (3600, 3630, 3640))
        with self.session_factory() as db:
            run, _ = admit_run(db, db.get(models.User, self.reviewer_id), db.get(models.AssistantSession, self.room),
                               AssistantChatIn(content='deadline regression'))
            run_id = run.id
            self.assertGreater(run_remaining_seconds(run), 3590)
            run.created_at = datetime.now(timezone.utc) - timedelta(seconds=3590)
            self.assertGreater(run_remaining_seconds(run), 9)
            self.assertLessEqual(run_remaining_seconds(run), 10)
            run.created_at -= timedelta(seconds=11)
            db.commit()
        async def silent_model(*args, **kwargs):
            await asyncio.sleep(60)
            yield {'event': 'delta', 'delta': 'must not complete'}
        with patch('app.assistant_service.stream_assistant', silent_model):
            asyncio.run(execute_run(self.session_factory, run_id, 'deadline regression', None))
        refreshed = self.client.get(self.base, headers=self.reviewer_headers).json()
        self.assertIsNone(refreshed['active_run'])
        saved = next(row for row in refreshed['runs'] if row['id'] == run_id)
        self.assertEqual(saved['status'], 'error')
        self.assertIn('1小时', saved['failure_message'])
        self.assertEqual(saved['run_timeout_seconds'], 3600)
        self.assertTrue(saved['deadline_at'].endswith('Z'))
        self.assertFalse(any(row['role'] == 'assistant' for row in refreshed['messages']))

    def test_expired_run_releases_database_lock_without_rerunning_model(self):
        from datetime import datetime, timedelta, timezone
        with self.session_factory() as db:
            run, _ = admit_run(db, db.get(models.User, self.reviewer_id), db.get(models.AssistantSession, self.room),
                               AssistantChatIn(content='过期运行'))
            run.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1); db.commit()
        with patch('app.assistant_service.run_agent_events') as model:
            page = self.client.get(self.base + '/events', headers=self.reviewer_headers).json()
            self.assertIsNone(page['active_run'])
            self.assertIn('run_end', [event['event'] for event in page['events']])
            model.assert_not_called()

    def test_skill_library_is_per_user_and_cannot_install_arbitrary_urls(self):
        catalog = self.client.get('/api/assistant/skill-library', headers=self.reviewer_headers).json()
        self.assertGreater(len(catalog), 0)
        skill_id = catalog[0]['id']
        self.assertFalse(catalog[0]['installed'])
        self.assertNotIn('instructions', catalog[0])
        self.assertEqual(self.client.put('/api/assistant/skill-library/' + skill_id, headers=self.reviewer_headers).status_code, 200)
        mine = self.client.get('/api/assistant/skill-library', headers=self.reviewer_headers).json()
        other = self.client.get('/api/assistant/skill-library', headers=self.expert_headers).json()
        self.assertTrue(next(item for item in mine if item['id'] == skill_id)['installed'])
        self.assertFalse(next(item for item in other if item['id'] == skill_id)['installed'])
        self.assertEqual(self.client.put('/api/assistant/skill-library/not-approved', headers=self.reviewer_headers).status_code, 404)

    def test_custom_skill_crud_is_owner_scoped_and_uses_optimistic_revision(self):
        endpoint = '/api/assistant/v1/skill-library/custom'
        created = self.client.post(endpoint, headers=self.reviewer_headers, json={
            'name': '合同付款核对', 'desc': '检查合同约定与付款材料是否一致',
            'instructions': '逐项列出合同金额、币种、收款方与付款材料的差异。',
        })
        self.assertEqual(created.status_code, 201, created.text)
        skill = created.json()
        self.assertTrue(skill['is_custom'])
        self.assertTrue(skill['editable'])
        self.assertEqual(skill['revision'], 1)
        detail = self.client.get(endpoint + '/' + skill['id'], headers=self.reviewer_headers)
        self.assertEqual(detail.status_code, 200)
        self.assertIn('逐项列出合同金额', detail.json()['instructions'])
        self.assertEqual(self.client.get(endpoint + '/' + skill['id'], headers=self.expert_headers).status_code, 404)
        mine = self.client.get('/api/assistant/v1/skills', headers=self.reviewer_headers).json()
        theirs = self.client.get('/api/assistant/v1/skills', headers=self.expert_headers).json()
        self.assertIn(skill['id'], [item['id'] for item in mine])
        self.assertNotIn(skill['id'], [item['id'] for item in theirs])
        self.invite()
        self.assertEqual(self.client.post(
            self.base + '/runs', headers=self.expert_headers,
            json={'content': '调用他人技能', 'skill_id': skill['id']},
        ).status_code, 404)
        self.assertEqual(self.client.put(
            endpoint + '/' + skill['id'], headers=self.expert_headers,
            json={'name': '越权编辑', 'desc': '不应保存', 'instructions': '修改其他人的内容。', 'expected_revision': 1},
        ).status_code, 404)

        updated = self.client.put(endpoint + '/' + skill['id'], headers=self.reviewer_headers, json={
            'name': '合同付款核对（更新）', 'desc': '增加收款主体复核',
            'instructions': '对照合同、收款方和付款材料，明确记录差异。', 'expected_revision': 1,
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()['revision'], 2)
        stale = self.client.put(endpoint + '/' + skill['id'], headers=self.reviewer_headers, json={
            'name': '覆盖旧版本', 'desc': '不应覆盖', 'instructions': '旧表单内容。', 'expected_revision': 1,
        })
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.client.delete(endpoint + '/' + skill['id'] + '?expected_revision=2', headers=self.expert_headers).status_code, 404)
        self.assertEqual(self.client.delete(endpoint + '/' + skill['id'] + '?expected_revision=2', headers=self.reviewer_headers).json(), {'deleted': True})
        self.assertNotIn(skill['id'], [item['id'] for item in self.client.get('/api/assistant/v1/skills', headers=self.reviewer_headers).json()])

    def test_workflow_client_uses_delegated_business_auth_and_resumes_same_run(self):
        import httpx
        from app.assistant_client import AssistantClient
        requests = []
        def handler(request):
            requests.append(request)
            if request.method == 'POST':
                return httpx.Response(202, json={"id": "run-contract"})
            return httpx.Response(200, json={"cursor": 4, "has_more": False, "events": [
                {"id": 4, "event": "message_end", "message": {"role": "assistant", "content": "需人工确认"}}
            ]})
        async def call():
            async with AssistantClient('http://business-api', 'delegated-jwt', transport=httpx.MockTransport(handler)) as sdk:
                return await sdk.ask(self.room, '核验材料', client_message_id='workflow-request-001')
        result = asyncio.run(call())
        self.assertEqual(result['content'], '需人工确认')
        self.assertTrue(all(request.headers['Authorization'] == 'Bearer delegated-jwt' for request in requests))
        self.assertTrue(all(request.url.path.startswith('/api/assistant/') for request in requests))


class RunTimestampTests(unittest.TestCase):
    def test_naive_database_timestamp_serializes_as_utc(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace
        from app.assistant_collaboration import run_out
        from app.assistant_schemas import AssistantRunOut
        source = SimpleNamespace(id='clock-test', status='running', session_id=1, user_id=1,
                                 client_message_id='clock-test', created_at=datetime(2026, 11, 18, 12))
        value = run_out(source)
        self.assertEqual(value['created_at'].tzinfo, timezone.utc)
        saved = AssistantRunOut.model_validate(value).model_dump(mode='json')
        self.assertEqual(saved['created_at'], '2026-11-18T12:00:00Z')
        self.assertEqual(saved['deadline_at'], '2026-11-18T13:00:00Z')
