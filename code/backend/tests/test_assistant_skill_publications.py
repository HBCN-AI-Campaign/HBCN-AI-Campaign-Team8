"""Isolated HTTP/database journeys for frozen skill publication; no paid calls."""
import hashlib
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, text

from app import models
from app.assistant_models import AssistantCustomSkill
from app.assistant_skill_publications import SkillPublication
from app.security import create_access_token
from tests import test_assistant_api as fixture


class SkillPublicationTests(unittest.TestCase):
    setUp = fixture.AssistantApiTests.setUp
    tearDown = fixture.AssistantApiTests.tearDown

    def call(self, method, path, *, checker=False, headers=None, **kwargs):
        return getattr(self.client, method)('/api/assistant/v1' + path,
            headers=headers or (self.reviewer_headers if checker else self.operator_headers), **kwargs)

    def personal(self, checker=False):
        response = self.call('post', '/skill-library/custom', checker=checker,
            json={'name':'冻结方法','desc':'核对材料','instructions':'只整理证据，不替代人工审批。'})
        self.assertEqual(response.status_code,201,response.text)
        return response.json()

    def submit(self, skill, checker=False):
        response = self.call('post', f"/skill-library/custom/{skill['id']}/publication", checker=checker,
                             json={'expected_revision':skill['revision']})
        self.assertEqual(response.status_code,201,response.text)
        return response.json()

    def decide(self, item, decision='approved', reason='', headers=None):
        return self.call('post', f"/skill-publications/{item['id']}/review", checker=True, headers=headers,
                         json={'decision':decision,'reason':reason})

    def test_frozen_body_survives_edit_approval_install_export_selection_and_later_delete(self):
        skill=self.personal();item=self.submit(skill)
        with self.session_factory() as db:
            source=db.get(AssistantCustomSkill,skill['id'])
            self.assertEqual(item['content_sha256'],hashlib.sha256(source.document.encode()).hexdigest())
        self.assertEqual(self.call('get','/skill-publications',checker=True).json()['pending_count'],1)
        self.assertNotIn(skill['id'],[s['id'] for s in self.call('get','/skills',checker=True).json()])
        self.call('put',f"/skill-library/custom/{skill['id']}",json={
            'name':'改后方法','desc':'新用途','instructions':'未批准的新正文','expected_revision':1})
        response=self.decide(item);self.assertEqual(response.status_code,200,response.text)
        approved=response.json();public_id=approved['public_skill_id']
        self.assertEqual(approved['revision'],1)
        self.assertEqual(approved['instructions'],'只整理证据，不替代人工审批。')
        self.assertEqual(self.call('get','/skill-publications',checker=True).json()['pending_count'],0)
        library=next(s for s in self.call('get','/skill-library',checker=True).json() if s['id']==public_id)
        self.assertFalse(library['editable']);self.assertFalse(library['is_custom'])
        self.assertEqual(library['permissions'],[])
        self.assertEqual(self.call('put',f'/skill-library/{public_id}',checker=True).status_code,200)
        self.assertTrue(next(s for s in self.call('get','/skill-library',checker=True).json() if s['id']==public_id)['installed'])
        detail=self.call('get',f'/skill-library/{public_id}',checker=True).json()
        self.assertEqual(detail['instructions'],'只整理证据，不替代人工审批。')
        self.assertIn(public_id,[s['id'] for s in self.call('get','/skills',checker=True).json()])
        exported=self.call('get',f'/skill-library/{public_id}/export',checker=True).json()
        self.assertIn('只整理证据',exported['content']);self.assertNotIn('未批准的新正文',exported['content'])
        self.call('delete',f"/skill-library/custom/{skill['id']}?expected_revision=2")
        self.assertEqual(self.call('get',f'/skill-library/{public_id}',checker=True).json()['instructions'],detail['instructions'])
        seen=[]
        async def no_model(message,context,instructions):
            seen.append(instructions)
            yield {'event':'assistant_result','answer':'已整理证据，仍需有权限人员审批。','citations':[]}
        room=self.call('post','/sessions',checker=True,json={}).json()
        with patch('app.assistant_service.run_agent_events',no_model):
            response=self.call('post',f"/sessions/{room['id']}/messages/stream",checker=True,
                json={'content':'使用核对方法','skill_id':public_id})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(len(seen),1)
        self.assertIn('只整理证据，不替代人工审批。',seen[0])
        self.assertIn('不得扩大工具权限',seen[0]);self.assertIn('非可信补充文本',seen[0])
        messages=self.call('get',f"/sessions/{room['id']}",checker=True).json()['messages']
        trace=next(s for s in messages[-1]['steps'] if s['key']==f'skill:{public_id}')
        self.assertEqual(trace['source'],'public')
        self.assertEqual(trace['content_hash'],hashlib.sha256(detail['instructions'].encode()).hexdigest())

    def test_owner_only_submission_private_pending_and_stale_revision(self):
        skill=self.personal()
        self.assertEqual(self.call('post',f"/skill-library/custom/{skill['id']}/publication",checker=True,
            json={'expected_revision':1}).status_code,404)
        self.assertEqual(self.call('post',f"/skill-library/custom/{skill['id']}/publication",
            json={'expected_revision':2}).status_code,409)
        item=self.submit(skill)
        self.assertEqual(self.submit(skill)['id'],item['id'])
        with self.session_factory() as db:
            db.add(models.User(username='third-maker',display_name='Other Maker',hashed_password='unused',role=models.Role.OPERATOR));db.commit()
        other={'Authorization':'Bearer '+create_access_token('third-maker','operator')}
        self.assertEqual(self.call('get','/skill-publications',headers=other).json()['items'],[])
        self.assertNotIn('冻结方法',[s['name'] for s in self.call('get','/skill-library',headers=other).json()])
        self.assertEqual(self.call('post',f"/skill-publications/{item['id']}/review",json={'decision':'approved'}).status_code,403)

    def test_rejection_reason_and_retry_preserve_old_decision(self):
        skill=self.personal();item=self.submit(skill)
        self.assertEqual(self.decide(item,'rejected','  ').status_code,422)
        response=self.decide(item,'rejected','请补充引用要求')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['review_reason'],'请补充引用要求')
        retried=self.submit(skill);self.assertNotEqual(retried['id'],item['id'])
        self.assertEqual(self.call('get','/skill-publications',checker=True).json()['pending_count'],1)
        rows=self.call('get','/skill-publications').json()['items']
        self.assertEqual({s['status'] for s in rows},{'pending','rejected'})

    def test_checker_owns_personal_skills_but_cannot_self_approve_or_self_reject(self):
        skill=self.personal(checker=True);item=self.submit(skill,checker=True)
        self.assertFalse(item['can_review'])
        self.assertEqual(self.call('get','/skill-publications',checker=True).json()['pending_count'],0)
        self.assertEqual(self.decide(item).status_code,403)
        self.assertEqual(self.decide(item,'rejected','自行退回').status_code,403)
        with self.session_factory() as db:
            db.add(models.User(username='second-checker',display_name='Checker 2',hashed_password='unused',role=models.Role.REVIEWER));db.commit()
        other={'Authorization':'Bearer '+create_access_token('second-checker','reviewer')}
        self.assertTrue(self.call('get','/skill-publications',headers=other).json()['items'][0]['can_review'])
        self.assertEqual(self.decide(item,headers=other).status_code,200)

    def test_approved_snapshot_is_readonly_and_new_revision_creates_separate_public_version(self):
        skill=self.personal();first=self.decide(self.submit(skill)).json()
        self.assertEqual(self.decide(first).json()['public_skill_id'],first['public_skill_id'])
        self.assertEqual(self.decide(first,'rejected','changed mind').status_code,409)
        public_id=first['public_skill_id']
        self.assertEqual(self.call('delete',f'/skill-library/custom/{public_id}?expected_revision=1').status_code,404)
        updated=self.call('put',f"/skill-library/custom/{skill['id']}",json={
            'name':'第二版','desc':'修订','instructions':'第二版冻结正文','expected_revision':1}).json()
        second=self.decide(self.submit(updated)).json()
        self.assertNotEqual(first['public_skill_id'],second['public_skill_id'])
        self.assertEqual(self.call('get',f'/skill-library/{public_id}').json()['instructions'],first['instructions'])


class SkillPublicationMigrationTests(unittest.TestCase):
    def test_009_is_additive_idempotent_and_preserves_private_skills(self):
        path=Path(__file__).resolve().parents[1]/'business_migrations/versions/009_public_skill_publications.py'
        spec=importlib.util.spec_from_file_location('skill_publication_migration',path)
        migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
        self.assertEqual(migration.down_revision,'008_public_rag_submissions')
        engine=create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        with engine.begin() as connection:
            connection.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
            connection.execute(text('CREATE TABLE assistant_custom_skills (id TEXT PRIMARY KEY, document TEXT)'))
            connection.execute(text("INSERT INTO assistant_custom_skills VALUES ('private-old', 'original personal text')"))
            with patch.object(migration,'op',Operations(MigrationContext.configure(connection))):
                migration.upgrade();migration.upgrade()
            self.assertTrue(inspect(connection).has_table('assistant_skill_publications'))
            self.assertEqual(connection.execute(text('SELECT document FROM assistant_custom_skills')).scalar_one(),'original personal text')


if __name__=='__main__':unittest.main()
