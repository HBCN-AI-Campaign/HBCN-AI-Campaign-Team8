"""Frozen review-actor grants and exact-library receipts, without providers."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import httpx
from app import models
from app.assistant_review_knowledge import freeze_review_knowledge, grant_hash, review_knowledge_config, knowledge_affected_findings
from app.assistant_business import _external_source_scope_valid

ID = '11111111-1111-4111-8111-111111111111'
SHA = 'a' * 64
DOC = {'id': ID, 'name': '本人资料.xlsx', 'sha256': SHA, 'scope': 'law', 'state': 'ready', 'retrievable': True}


class ReviewKnowledgeActorTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.db.get.return_value = SimpleNamespace(id=7, is_active=True, role=models.Role.OPERATOR)

    def grant(self, actor=7, personal=None):
        with patch('app.assistant_review_knowledge.live_shared_catalog', return_value=[DOC]), \
             patch('app.assistant_review_knowledge.personal_request', return_value=httpx.Response(200, json={'documents': personal or []})) as request:
            grant = freeze_review_knowledge(self.db, actor)
        return grant, request

    def test_actor_is_frozen_and_empty_personal_library_keeps_shared(self):
        grant, request = self.grant()
        request.assert_called_once_with('GET', '/api/v1/documents', user_id=7)
        self.assertEqual(grant['actor_id'], 7)
        self.assertEqual(grant['libraries']['personal']['owner_id'], 7)
        self.assertEqual(grant['libraries']['personal']['documents'], [])
        self.assertEqual(grant['libraries']['shared']['documents'][0]['document_id'], ID)
        self.assertNotIn('Authorization', str(grant))
        other, _ = self.grant(actor=8)
        self.assertNotEqual(grant['snapshot_hash'], other['snapshot_hash'])

    def test_personal_failure_is_explicit_and_does_not_remove_public(self):
        with patch('app.assistant_review_knowledge.live_shared_catalog', return_value=[DOC]), \
             patch('app.assistant_review_knowledge.personal_request', side_effect=ValueError('namespace unavailable')):
            grant = freeze_review_knowledge(self.db, 7)
        self.assertEqual(grant['libraries']['personal']['status'], 'unavailable')
        self.assertEqual(grant['libraries']['shared']['status'], 'available')

    def test_no_actor_never_borrows_a_personal_namespace(self):
        grant, request = self.grant(actor=None)
        request.assert_not_called()
        self.assertNotIn('personal', grant['libraries'])

    def test_receipt_requires_matching_library_owner_uuid_sha_and_scope(self):
        grant, _ = self.grant(personal=[DOC])
        source = {'tool_name': 'rag_search', 'library': 'personal', 'owner_id': 7,
                  'document_id': ID, 'content_sha256': SHA, 'scope': 'law'}
        self.assertTrue(_external_source_scope_valid(source, grant))
        for key, value in [('owner_id', 8), ('library', 'unknown'), ('document_id', 'other'), ('content_sha256', 'b'*64), ('scope', 'project_design')]:
            self.assertFalse(_external_source_scope_valid({**source, key: value}, grant), key)

    def test_enqueue_identity_cannot_reuse_another_actors_payload(self):
        from app.business_review import execution
        task = SimpleNamespace(id=5, submitted_by=44, association_data={}, association_confirmation_required=False,
                               status=models.TaskStatus.TO_RECHECK)
        grants = [self.grant(actor=7)[0], self.grant(actor=8)[0]]
        row = SimpleNamespace(id='request', owner_id=44)
        with patch.object(execution, 'eager_load_verifications'), patch.object(execution, 'persist_working_values'), \
             patch.object(execution, 'input_fingerprint', return_value='same-material'), \
             patch.object(execution, 'accept_execution', return_value=row) as accept, \
             patch.object(execution, 'get_execution', return_value={'state': 'queued'}), \
             patch('app.rule_management.service.capture_snapshot', return_value={'snapshot_hash': 'rules'}), \
             patch('app.business_review.incremental.code_version', return_value='code'), \
             patch('app.assistant_review_knowledge.freeze_review_knowledge', side_effect=grants):
            execution.enqueue_review(self.db, task, 7)
            execution.enqueue_review(self.db, task, 8)
        first, second = [call.kwargs for call in accept.call_args_list]
        self.assertEqual(first['owner_id'], 44)
        self.assertEqual(first['payload']['review_knowledge']['actor_id'], 7)
        self.assertEqual(second['payload']['review_knowledge']['actor_id'], 8)
        self.assertNotEqual(first['batch_id'], second['batch_id'])

    def test_detached_worker_context_is_preserved_in_evaluation(self):
        from app.business_review import orchestration
        task = SimpleNamespace(task_code='synthetic', documents=[])
        grant, _ = self.grant()
        def evaluate(task, *args, **kwargs):
            self.assertEqual(task.review_knowledge, grant)
            return [], {}
        with patch.object(orchestration, 'run_all', return_value=[]), \
             patch.object(orchestration, 'evaluate_review', side_effect=evaluate), \
             patch('app.business_review.service.persist_working_values'):
            orchestration.evaluate_snapshot(task, None, 7, review_knowledge=grant)

    def test_authorization_change_resumes_only_failed_and_changed_source_items(self):
        grant, _ = self.grant(actor=8, personal=[DOC])
        previous = SimpleNamespace(id=9, findings=[
            {'finding_id': 'failed', 'c1_review': {'service_error': 'timeout'}},
            {'finding_id': 'private-old-owner', 'data_dependency_receipts': [{
                'library': 'personal', 'owner_id': 7, 'document_id': ID, 'content_sha256': SHA}]},
            {'finding_id': 'public-retained', 'data_dependency_receipts': [{
                'library': 'shared', 'owner_id': None, 'document_id': ID, 'content_sha256': SHA}]},
            {'finding_id': 'unrelated', 'c1_review': {'status': 'pass'}}])
        self.assertEqual(knowledge_affected_findings(previous, grant), ['failed', 'private-old-owner'])

    def test_runtime_config_uses_frozen_actor_and_never_dependency_owner(self):
        grant, _ = self.grant(personal=[DOC])
        with patch('app.assistant_review_knowledge.personal_config', return_value=('http://private.test', {'Authorization': 'private'})) as config, \
             patch('app.assistant_review_knowledge.settings.RAG_BASE_URL', 'http://shared.test'), \
             patch('app.assistant_review_knowledge.settings.RAG_SERVICE_TOKEN', 'shared'), \
             patch('app.database.SessionLocal') as session:
            session.return_value.__enter__.return_value = self.db
            runtime = review_knowledge_config(grant)
        config.assert_called_once_with(7)
        self.assertEqual(runtime['owner_id'], 7)
        self.assertEqual(runtime['shared']['owner_id'], None)
        changed = deepcopy(grant)
        changed['libraries']['personal']['owner_id'] = 8
        changed['snapshot_hash'] = grant_hash(changed)
        with self.assertRaisesRegex(ValueError, '身份'):
            review_knowledge_config(changed)
