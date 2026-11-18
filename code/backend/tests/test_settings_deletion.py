"""Deletion checks use isolated SQLite and mocked RAG; no business data/services."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
import unittest

from sqlalchemy.orm import Session
from fastapi import HTTPException

from tests import test_rule_management as fixtures
from app.rule_management import service
from app.rule_management.sdk_adapter import sdk_binding
from app.business_review.rule_settings import bind_rule_settings
from app.business_review.rule_settings import snapshot_receipt, annotate_current_rule_configuration
from app.business_review.scoped_review import changed_rule_ids
from app.rule_engine.runner import run_all
from app.routers import assistant_rag
from app.models import Role


class RuleDeletionTests(unittest.TestCase):
    rule_id = 'R17S01'
    setUp = fixtures.RuleManagementTests.setUp
    new_engine = fixtures.RuleManagementTests.new_engine
    api_client = fixtures.RuleManagementTests.api_client
    headers = fixtures.RuleManagementTests.headers
    def test_delete_preserves_history_and_stops_both_layers(self):
        with Session(self.engine) as db:
            old = service.get_revision(db, self.rule_id)
            frozen = service.capture_snapshot(db)
            row = service.delete_rule(db, self.rule_id, old['version'], '受控离线测试', self.operator)
            db.commit()
            self.assertTrue(row['deleted'])
            self.assertEqual(service.get_revision(db, self.rule_id, old['version']), old)
            self.assertEqual(len(service.history(db, self.rule_id)), 2)
            with self.assertRaises(LookupError):
                service.get_revision(db, self.rule_id)
            self.assertNotIn(self.rule_id, {r['rule_id'] for r in service.list_rules(db)})
            snapshot = service.capture_snapshot(db)
            self.assertNotEqual(frozen['snapshot_hash'], snapshot['snapshot_hash'])
            self.assertIn(self.rule_id, frozen['rules'])
            self.assertIn(self.rule_id, snapshot['deleted_rules'])
            other_id = next(iter(snapshot['rules']))
            binding = sdk_binding(snapshot, other_id, other_id, [])
            self.assertEqual(binding['business_rule_id'], other_id)
            self.assertEqual(binding['snapshot_hash'], snapshot['snapshot_hash'])
            prior = SimpleNamespace(findings=[], decision_model={'rule_settings_snapshot': snapshot_receipt(frozen)})
            self.assertIn(self.rule_id, changed_rule_ids(prior, snapshot))
            prior.decision_model['rule_settings_snapshot'] = snapshot_receipt(snapshot)
            self.assertNotIn(self.rule_id, changed_rule_ids(prior, snapshot))
            overlay = annotate_current_rule_configuration([{'rule_id': self.rule_id, 'status': 'fail'}], snapshot)[0]
            self.assertEqual(overlay['status'], 'fail')
            self.assertTrue(overlay['current_rule_configuration']['deleted'])
            evaluate = Mock(side_effect=AssertionError('deleted rule must not execute'))
            with patch('app.rule_engine.runner.RULES', [SimpleNamespace(id=self.rule_id, evaluate=evaluate)]):
                self.assertEqual(run_all([], rule_snapshot=snapshot), [])
            evaluate.assert_not_called()
            findings = [{'rule_id': self.rule_id, 'finding_id': self.rule_id}]
            self.assertEqual(bind_rule_settings(SimpleNamespace(documents=[]), findings, snapshot), {})
            self.assertEqual(findings, [])

    def test_delete_api_conflict_and_historical_read(self):
        path = '/api/settings/rules/' + self.rule_id
        bad = self.client.delete(path + '?expected_version=100', headers=self.headers())
        self.assertEqual(bad.status_code, 409)
        response = self.client.delete(path + '?expected_version=1', headers=self.headers())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(path, headers=self.headers()).status_code, 404)
        self.assertEqual(self.client.get(path + '/versions/1', headers=self.headers()).status_code, 200)
        self.assertEqual(self.client.get(path + '/versions', headers=self.headers()).status_code, 200)


class MaterialDeletionTests(unittest.TestCase):
    document_id = '00000000-0000-4000-8000-000000000001'
    sha = 'a' * 64

    def test_personal_delete_uses_only_authenticated_namespace(self):
        response = Mock()
        response.json.return_value = {'document': {'id': self.document_id, 'state': 'withdrawn'}}
        with patch.object(assistant_rag, '_request', AsyncMock(return_value=response)) as request:
            asyncio.run(assistant_rag.delete_personal_document(self.document_id,
                assistant_rag.DocumentDelete(expected_sha256=self.sha), SimpleNamespace(id=27)))
            request.assert_awaited_once_with('POST', f'/api/v1/documents/{self.document_id}/withdraw',
                user_id=27, json={'expected_sha256': self.sha, 'reason': 'authorization_revoked'})

    def test_personal_restore_uses_same_owner_and_exact_sha(self):
        response = Mock()
        response.json.return_value = {'document': {'id': self.document_id, 'state': 'ready'}}
        with patch.object(assistant_rag, '_request', AsyncMock(return_value=response)) as request:
            asyncio.run(assistant_rag.restore_personal_document(self.document_id,
                assistant_rag.DocumentDelete(expected_sha256=self.sha), SimpleNamespace(id=27)))
            request.assert_awaited_once_with('POST', f'/api/v1/documents/{self.document_id}/restore',
                user_id=27, json={'expected_sha256': self.sha})

    def test_public_delete_rejects_maker_before_contacting_rag(self):
        with patch.object(assistant_rag, '_request', AsyncMock()) as request:
            with self.assertRaises(HTTPException) as error:
                asyncio.run(assistant_rag.delete_shared_document(self.document_id,
                    assistant_rag.DocumentDelete(expected_sha256=self.sha),
                    SimpleNamespace(id=27, role=Role.OPERATOR), Mock()))
            self.assertEqual(error.exception.status_code, 403)
            request.assert_not_awaited()

    def test_public_delete_checks_version_before_withdraw(self):
        with patch.object(assistant_rag, '_visible_shared_document', AsyncMock(return_value={'content_sha256': 'b'*64})), \
             patch.object(assistant_rag, '_request', AsyncMock()) as request:
            with self.assertRaises(HTTPException) as error:
                asyncio.run(assistant_rag.delete_shared_document(self.document_id,
                    assistant_rag.DocumentDelete(expected_sha256=self.sha),
                    SimpleNamespace(id=27, role=Role.REVIEWER), Mock()))
            self.assertEqual(error.exception.status_code, 409)
            request.assert_not_awaited()

    def test_current_personal_directory_excludes_withdrawn(self):
        response = Mock()
        response.json.return_value = {'documents': [{'id': 'old', 'state': 'withdrawn'}, {'id': 'live', 'state': 'ready'}]}
        with patch.object(assistant_rag, '_request', AsyncMock(return_value=response)):
            result = asyncio.run(assistant_rag.documents(SimpleNamespace(id=27)))
        self.assertEqual(result['documents'], [{'id': 'live', 'state': 'ready'}])

    def test_withdrawn_shared_source_is_history_only_not_current(self):
        doc = {'id': self.document_id, 'sha256': self.sha, 'state': 'withdrawn', 'scope': 'law'}
        response = Mock()
        response.json.return_value = {'documents': [doc]}
        db = Mock()
        db.scalars.return_value = []
        with patch.object(assistant_rag, '_request', AsyncMock(return_value=response)):
            with self.assertRaises(HTTPException):
                asyncio.run(assistant_rag._visible_shared_document(self.document_id, db))
            historical = asyncio.run(assistant_rag._visible_shared_document(self.document_id, db, historical=True))
        self.assertEqual(historical['content_sha256'], self.sha)
        self.assertEqual(historical['state'], 'withdrawn')

    def test_public_delete_withdraws_and_preserves_publication_audit(self):
        row = SimpleNamespace(status='published', events=[{'action': 'published'}])
        db = Mock()
        db.scalars.return_value = [row]
        response = Mock()
        response.json.return_value = {'document': {'id': self.document_id, 'state': 'withdrawn'}}
        with patch.object(assistant_rag, '_visible_shared_document', AsyncMock(return_value={'content_sha256': self.sha})), \
             patch.object(assistant_rag, '_request', AsyncMock(return_value=response)) as request:
            result = asyncio.run(assistant_rag.delete_shared_document(self.document_id,
                assistant_rag.DocumentDelete(expected_sha256=self.sha),
                SimpleNamespace(id=27, role=Role.REVIEWER, display_name='Checker'), db))
        self.assertEqual(row.status, 'withdrawn')
        self.assertEqual(row.events[0]['action'], 'published')
        self.assertEqual(row.events[-1]['action'], 'withdrawn')
        self.assertEqual(result['document']['state'], 'withdrawn')
        self.assertNotIn('user_id', request.call_args.kwargs)
        db.commit.assert_called_once()


if __name__ == '__main__':
    unittest.main()
