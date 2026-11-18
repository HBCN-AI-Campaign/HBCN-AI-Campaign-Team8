"""Personal rule dependencies keep the actual actor, library, and live version."""
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.assistant_rule_data_sources import resolve_rule_data_dependency
from app.business_review.rule_data_dependencies import DependencyUnavailable, load_rule_data_dependency
from app.rule_management.schemas import DataDependency

DOC = '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc'
SHA = 'a' * 64


def metadata(state='ready'):
    return {'document': {'id': DOC, 'name': '本人日历.md', 'sha256': SHA,
                         'state': state, 'retrievable': state == 'ready', 'chunk_count': 1}}


def active_db():
    db = MagicMock()
    db.get.return_value = SimpleNamespace(is_active=True, role='operator')
    return db


def grant(actor, documents=None, library='personal'):
    return {'actor_id': actor, 'libraries': {
        'personal': {'owner_id': actor, 'status': 'available',
                     'documents': ([{'document_id': DOC, 'content_sha256': SHA}]
                                   if documents is None and library == 'personal' else documents or [])},
        'shared': {'owner_id': None, 'status': 'available',
                   'documents': [{'document_id': DOC, 'content_sha256': SHA}] if library == 'shared' else []}}}


class PersonalRuleDataTests(unittest.TestCase):
    def test_legacy_dependency_keeps_shared_library(self):
        item = DataDependency(document_id=DOC)
        self.assertEqual(item.library, 'shared')
        self.assertIsNone(item.owner_id)

    def test_personal_save_freezes_calling_actor_and_current_version_without_publication(self):
        response = MagicMock()
        response.json.return_value = metadata()
        with patch('app.assistant_rule_data_sources.personal_request', return_value=response) as request, \
             patch('app.assistant_rule_data_sources.trusted_shared_document') as shared:
            result = resolve_rule_data_dependency(active_db(), {'document_id': DOC, 'library': 'personal'}, 7)
        self.assertEqual(result['owner_id'], 7)
        self.assertEqual(result['content_sha256'], SHA)
        self.assertEqual(result['library'], 'personal')
        request.assert_called_once_with('GET', f'/api/v1/documents/{DOC}', user_id=7)
        shared.assert_not_called()

    def test_foreign_personal_dependency_never_requests_the_other_namespace(self):
        with patch('app.assistant_rule_data_sources.personal_request') as request:
            with self.assertRaisesRegex(ValueError, '其他经办人'):
                resolve_rule_data_dependency(MagicMock(), {'document_id': DOC, 'library': 'personal', 'owner_id': 8}, 7)
        request.assert_not_called()

    def test_withdrawn_personal_source_cannot_be_bound(self):
        response = MagicMock()
        response.json.return_value = metadata('withdrawn')
        with patch('app.assistant_rule_data_sources.personal_request', return_value=response):
            with self.assertRaisesRegex(ValueError, '已删除'):
                resolve_rule_data_dependency(active_db(), {'document_id': DOC, 'library': 'personal'}, 7)

    def test_shared_save_uses_live_catalog_and_no_personal_namespace(self):
        with patch('app.assistant_rule_data_sources.trusted_shared_document',
                   return_value=SimpleNamespace(title='公共日历', content_sha256=SHA)) as shared, \
             patch('app.assistant_rule_data_sources.personal_request') as personal:
            result = resolve_rule_data_dependency(MagicMock(), {'document_id': DOC}, 7)
        self.assertEqual(result['library'], 'shared')
        self.assertIsNone(result['owner_id'])
        self.assertEqual(result['content_sha256'], SHA)
        self.assertEqual(shared.call_args.args[1:], (DOC, None))
        personal.assert_not_called()

    def test_worker_uses_frozen_actor_even_when_task_submitter_is_someone_else(self):
        response = MagicMock()
        response.json.side_effect = [metadata(), {'sources': [{'document_id': DOC,
            'content_sha256': SHA, 'page': 1, 'chunk_id': 'calendar-1', 'content': '2024年2月18日上班。'}]}]
        dependency = {'document_id': DOC, 'library': 'personal', 'owner_id': 7,
                      'content_sha256': SHA, 'purpose': '日期安排'}
        task = SimpleNamespace(documents=[], submitted_by=99, review_knowledge=grant(7))
        session = MagicMock()
        session.__enter__.return_value = active_db()
        with patch('app.database.SessionLocal', return_value=session), \
             patch('app.assistant_rule_data_sources.personal_request', return_value=response) as metadata_read, \
             patch('app.assistant_rag_scope.personal_request', return_value=response) as retrieval:
            result = load_rule_data_dependency(dependency, task)
        self.assertEqual(metadata_read.call_args.kwargs['user_id'], 7)
        self.assertEqual(retrieval.call_args.kwargs['user_id'], 7)
        self.assertEqual(retrieval.call_args.kwargs['json']['document_ids'], [DOC])
        self.assertEqual(result['library'], 'personal')
        self.assertEqual(result['owner_id'], 7)
        self.assertEqual(result['content_sha256'], SHA)
        self.assertIn(f'/rag/documents/{DOC}/source', result['passages'][0]['source_url'])
        self.assertNotIn('/rag/library/', result['passages'][0]['source_url'])

    def test_worker_rejects_foreign_owner_or_absent_actor_before_network(self):
        dependency = {'document_id': DOC, 'library': 'personal', 'owner_id': 8, 'content_sha256': SHA}
        with patch('app.assistant_rule_data_sources.personal_request') as request:
            for context in (grant(7), None):
                with self.subTest(context=context), self.assertRaises(DependencyUnavailable):
                    load_rule_data_dependency(dependency, SimpleNamespace(documents=[], review_knowledge=context))
        request.assert_not_called()

    def test_deleted_source_not_in_new_grant_does_not_use_old_cached_body(self):
        dependency = {'document_id': DOC, 'library': 'personal', 'owner_id': 7, 'content_sha256': SHA}
        with patch('app.assistant_rule_data_sources.personal_request') as request:
            with self.assertRaisesRegex(DependencyUnavailable, '已删除'):
                load_rule_data_dependency(dependency,
                    SimpleNamespace(documents=[], review_knowledge=grant(7, documents=[])))
        request.assert_not_called()

    def test_source_withdrawn_after_submission_still_fails_before_retrieval(self):
        response = MagicMock()
        response.json.return_value = metadata('withdrawn')
        dependency = {'document_id': DOC, 'library': 'personal', 'owner_id': 7, 'content_sha256': SHA}
        session = MagicMock()
        session.__enter__.return_value = active_db()
        with patch('app.database.SessionLocal', return_value=session), \
             patch('app.assistant_rule_data_sources.personal_request', return_value=response), \
             patch('app.assistant_rag_scope.personal_request') as retrieval:
            with self.assertRaisesRegex(DependencyUnavailable, '已删除'):
                load_rule_data_dependency(dependency, SimpleNamespace(documents=[], review_knowledge=grant(7)))
        retrieval.assert_not_called()

    def test_revoked_actor_cannot_read_personal_source_even_with_old_grant(self):
        db = active_db()
        db.get.return_value.is_active = False
        with patch('app.assistant_rule_data_sources.personal_request') as request:
            with self.assertRaisesRegex(ValueError, '权限当前不可用'):
                resolve_rule_data_dependency(db,
                    {'document_id': DOC, 'library': 'personal', 'owner_id': 7, 'content_sha256': SHA}, 7)
        request.assert_not_called()

    def test_empty_personal_library_does_not_block_shared_dependency(self):
        dependency = {'document_id': DOC, 'content_sha256': SHA}
        response = MagicMock()
        response.json.return_value = {'sources': [{'document_id': DOC, 'content_sha256': SHA,
                                                  'page': 1, 'content': '公共日历依据'}]}
        with patch('app.database.SessionLocal', return_value=MagicMock()), \
             patch('app.assistant_rule_data_sources.trusted_shared_document',
                   return_value=SimpleNamespace(title='公共日历', content_sha256=SHA)), \
             patch('app.business_review.rule_data_dependencies.settings') as settings, \
             patch('app.business_review.rule_data_dependencies.httpx.post', return_value=response), \
             patch('app.assistant_rule_data_sources.personal_request') as personal:
            settings.RAG_BASE_URL = 'http://shared.test'
            settings.RAG_SERVICE_TOKEN = 'fixture'
            settings.ASSISTANT_RAG_REQUEST_TIMEOUT = 5
            result = load_rule_data_dependency(dependency,
                SimpleNamespace(documents=[], review_knowledge=grant(7, documents=[], library='shared')))
        self.assertEqual(result['status'], 'loaded')
        self.assertEqual(result['library'], 'shared')
        personal.assert_not_called()


if __name__ == '__main__':
    unittest.main()
