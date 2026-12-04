import asyncio
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from app.routers import assistant_rag as module


class SharedRetrievalTest(unittest.TestCase):
    def run_lookup(self, source_id):
        doc_id = '11111111-1111-4111-8111-111111111111'
        request = AsyncMock(side_effect=[
            httpx.Response(200, json={'documents': []}),
            httpx.Response(200, json={'scope': 'business_rules', 'sources': [{'document_id': source_id}]}),
        ])
        with patch.object(module, '_request', request), patch.object(module, 'shared_catalog', return_value=[{'document_id': doc_id, 'status': 'published', 'scope': 'business_rules', 'content_sha256': 'a'*64}]):
            result = asyncio.run(module.shared_retrieval({'query': 'FOL terms'}, object()))
        return result, request

    def test_shared_lookup_does_not_use_personal_namespace(self):
        result, request = self.run_lookup('11111111-1111-4111-8111-111111111111')
        self.assertNotIn('user_id', request.call_args.kwargs)
        self.assertEqual(request.call_args.args, ('POST', '/api/v1/retrievals'))
        self.assertIn('/library/documents/', result['sources'][0]['source_url'])

    def test_non_visible_source_is_rejected(self):
        with self.assertRaises(HTTPException) as error:
            self.run_lookup('22222222-2222-4222-8222-222222222222')
        self.assertEqual(error.exception.status_code, 502)

    def test_invalid_scope_stops_before_remote_lookup(self):
        with patch.object(module, '_request', AsyncMock()) as request:
            with self.assertRaises(HTTPException):
                asyncio.run(module.shared_retrieval({'query':'FOL', 'scope':'personal'}, object()))
            request.assert_not_called()
