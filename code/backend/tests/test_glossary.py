"""Offline real ORM persistence and authenticated API tests; no running services."""
import tempfile
import unittest
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker
from app.database import Base, get_db
from app.models import User, Role
from app.security import create_access_token
from app.glossary.migrate import migrate, load_research
from app.glossary.models import GlossaryEntry, GlossaryRevision
from app.glossary.schemas import EditEntry
from app.glossary.service import edit_entry
from app.routers.glossary import router


class GlossaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_engine('sqlite:///' + str(Path(self.temp.name) / 'terms.db'),
                                    connect_args={'check_same_thread': False})
        User.__table__.create(self.engine)
        migrate(self.engine)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        with self.sessions() as db:
            db.add_all([User(username='review', display_name='审核测试', hashed_password='unused', role=Role.REVIEWER),
                        User(username='operator', display_name='经办测试', hashed_password='unused', role=Role.OPERATOR)])
            db.commit()
        app = FastAPI(); app.include_router(router)
        def dependency():
            with self.sessions() as db:
                yield db
        app.dependency_overrides[get_db] = dependency
        self.client = TestClient(app)
        self.auth = {'Authorization': 'Bearer ' + create_access_token('review', 'reviewer')}
        self.operator = {'Authorization': 'Bearer ' + create_access_token('operator', 'operator')}

    def tearDown(self):
        self.client.close(); self.engine.dispose(); self.temp.cleanup()

    def test_save_reopen_history_and_idempotent_import(self):
        before = self.client.get('/api/glossary/T003', headers=self.auth).json()
        saved = self.client.put('/api/glossary/T003', headers=self.auth,
            json={'revision': 1, 'user_note': '测试修订说明', 'aliases': ['汇款说明']})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()['revision'], 2)
        migrate(self.engine)
        with self.sessions() as db:
            row = db.get(GlossaryEntry, 'T003')
            self.assertEqual(row.content['user_note'], '测试修订说明')
            self.assertEqual(row.content['source_definition'], before['source_definition'])
            self.assertEqual(db.scalar(select(func.count()).select_from(GlossaryEntry)), 42)
        history = self.client.get('/api/glossary/T003/history', headers=self.auth).json()
        self.assertEqual([h['revision'] for h in history], [2, 1])
        self.assertEqual(history[0]['before']['user_note'], '')
        self.assertEqual(history[0]['actor_name'], '审核测试')
        self.assertEqual(history[0]['reason'], '')
        self.assertEqual(history[1]['after']['source_definition'], before['source_definition'])
        self.assertEqual(self.client.get('/api/glossary', params={'q':'汇款说明'}, headers=self.auth).json()['terms'][0]['id'], 'T003')

    def test_permissions_provenance_and_stale_requests(self):
        self.assertEqual(self.client.get('/api/glossary').status_code, 401)
        self.assertFalse(self.client.get('/api/glossary', headers=self.operator).json()['can_edit'])
        payload = {'revision': 1, 'user_note': 'x', 'aliases': []}
        self.assertEqual(self.client.put('/api/glossary/T001', headers=self.operator, json=payload).status_code, 403)
        self.assertEqual(self.client.put('/api/glossary/T001', headers=self.auth, json={**payload, 'source_definition':'伪造'}).status_code, 422)
        self.assertEqual(self.client.put('/api/glossary/T001', headers=self.auth, json=payload).status_code, 200)
        self.assertEqual(self.client.put('/api/glossary/T001', headers=self.auth, json=payload).status_code, 409)
        self.assertEqual(self.client.get('/api/glossary/missing', headers=self.auth).status_code, 404)

    def test_two_sessions_cannot_overwrite_stale_snapshot(self):
        with self.sessions() as a, self.sessions() as b:
            stale = b.get(GlossaryEntry, 'T001')
            actor = a.scalar(select(User).where(User.username == 'review'))
            edit_entry(a, 'T001', EditEntry(revision=1, user_note='first'), actor)
            self.assertEqual(stale.revision, 1)
            with self.assertRaises(HTTPException) as conflict:
                edit_entry(b, 'T001', EditEntry(revision=1, user_note='second'), actor)
            self.assertEqual(conflict.exception.status_code, 409)
        with self.sessions() as db:
            self.assertEqual(db.get(GlossaryEntry, 'T001').content['user_note'], 'first')
            self.assertEqual(db.scalar(select(func.count()).select_from(GlossaryRevision)
                .where(GlossaryRevision.entry_id == 'T001')), 2)

    def test_research_preserves_gaps_and_context(self):
        terms = load_research()['terms']
        self.assertEqual(len(terms), 42)
        self.assertEqual(sum(t['original_13'] for t in terms), 13)
        self.assertFalse(next(t for t in terms if t['term'] == '待核实')['authority'])
        self.assertTrue(next(t for t in terms if t['term'] == '汇款附言')['authority'])
        self.assertFalse(terms[-1]['authority'])
        for t in terms:
            self.assertTrue(t['scope']); self.assertTrue(t['sources']); self.assertTrue(t['version_status'])
