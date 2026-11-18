"""Shared directory trust and exact-version validation; no providers."""
import unittest
import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
from fastapi import HTTPException

from app.assistant_rag_catalog import shared_catalog, trusted_shared_document


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        self.db.scalars.return_value = []
        self.doc = {'id': 'legacy-uuid', 'name': '规则.xlsx', 'sha256': 'a' * 64,
                    'scope': 'business_rules', 'state': 'ready', 'retrievable': True, 'chunk_count': 18}

    def test_legacy_shared_files_have_identity_without_fabricated_checker_approval(self):
        item = shared_catalog(self.db, [self.doc])[0]
        self.assertEqual(item['document_id'], self.doc['id'])
        self.assertEqual(item['content_sha256'], self.doc['sha256'])
        self.assertEqual(item['source_kind'], 'legacy')
        self.assertEqual(item['approval_status'], 'not_applicable')
        self.assertEqual(item['origin'], '历史共享导入')

    def test_pending_approval_copy_is_not_a_legacy_document(self):
        row = MagicMock(shared_document_id=self.doc['id'], status='pending', content_sha256=self.doc['sha256'])
        self.db.scalars.return_value = [row]
        self.assertEqual(shared_catalog(self.db, [self.doc]), [])

    def test_known_unpublished_uuid_cannot_bypass_directory_via_source_or_content(self):
        from app.routers import assistant_rag
        self.doc['id'] = '11111111-1111-4111-8111-111111111111'
        self.db.scalars.return_value = [SimpleNamespace(shared_document_id=self.doc['id'],
            status='publishing', content_sha256=self.doc['sha256'])]
        async def request(method, path, **kwargs):
            self.assertEqual(path, '/api/v1/documents')
            return httpx.Response(200, json={'documents': [self.doc]})
        with patch.object(assistant_rag, '_request', request):
            for handler in (assistant_rag.library_source, assistant_rag.library_content):
                with self.assertRaises(HTTPException) as error:
                    asyncio.run(handler(self.doc['id'], db=self.db))
                self.assertEqual(error.exception.status_code, 404)

    def test_user_authorized_initialization_is_never_presented_as_checker_approval(self):
        self.db.scalars.return_value = [SimpleNamespace(shared_document_id=self.doc['id'], status='published',
            content_sha256=self.doc['sha256'], reviewer_id=None, title='规则.xlsx',
            events=[{'action': 'development_initialization_import', 'approval_performed': False}])]
        item = shared_catalog(self.db, [self.doc])[0]
        self.assertEqual(item['source_kind'], 'system')
        self.assertEqual(item['approval_status'], 'not_applicable')

    def test_live_validation_freezes_latest_and_rejects_wrong_or_unretrievable_version(self):
        with patch('app.assistant_rag_catalog.settings.RAG_BASE_URL', 'http://shared.test'), \
             patch('app.assistant_rag_catalog.settings.RAG_SERVICE_TOKEN', 'fixture'), \
             patch('app.assistant_rag_catalog.httpx.get') as get:
            get.return_value = httpx.Response(200, json={'documents': [self.doc]},
                                            request=httpx.Request('GET', 'http://shared.test/api/v1/documents'))
            self.assertEqual(trusted_shared_document(self.db, self.doc['id'], None).content_sha256, self.doc['sha256'])
            self.assertIsNone(trusted_shared_document(self.db, self.doc['id'], 'b' * 64))
            self.doc['retrievable'] = False
            get.return_value = httpx.Response(200, json={'documents': [self.doc]},
                                            request=httpx.Request('GET', 'http://shared.test/api/v1/documents'))
            self.assertIsNone(trusted_shared_document(self.db, self.doc['id'], None))
