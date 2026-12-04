import asyncio
import unittest
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace

import httpx
from fastapi import HTTPException

from app.routers import assistant_rag


class AssistantRagProxyTest(unittest.TestCase):
    def test_shared_flag_defaults_off_and_is_exposed_by_public_directory(self):
        self.assertIs(assistant_rag.settings.__class__.model_fields['RAG_SHARED_READ_ONLY'].default, False)
        response = httpx.Response(200, json={'documents': []})
        with patch.object(assistant_rag.settings, 'RAG_SHARED_READ_ONLY', True), \
             patch.object(assistant_rag, '_request', AsyncMock(return_value=response)), \
             patch.object(assistant_rag, 'shared_catalog', return_value=[]):
            result = asyncio.run(assistant_rag.public_library_documents(object()))
        self.assertEqual(result, {'documents': [], 'read_only': True})

    def test_shared_read_only_keeps_personal_delete_scoped_to_its_owner(self):
        with patch.object(assistant_rag.settings, 'RAG_SHARED_READ_ONLY', True), \
             patch.object(assistant_rag, '_request', AsyncMock(return_value=httpx.Response(200,json={'deleted':True}))) as request:
            result = asyncio.run(assistant_rag.delete_personal_document('11111111-1111-4111-8111-111111111111',
                assistant_rag.DocumentDelete(expected_sha256='a'*64), SimpleNamespace(id=7)))
        self.assertTrue(result['deleted'])
        self.assertEqual(request.call_args.kwargs['user_id'], 7)

    def test_forwards_service_token_and_json(self):
        seen = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["authorization"] = request.headers.get("authorization")
            seen["accept"] = request.headers.get("accept")
            return httpx.Response(200, json={"documents": []})

        transport = httpx.MockTransport(handler)
        client = httpx.AsyncClient(transport=transport)
        with patch.object(assistant_rag.settings, "RAG_BASE_URL", "http://rag.test"), \
             patch.object(assistant_rag.settings, "RAG_SERVICE_TOKEN", "server-only"), \
             patch("app.routers.assistant_rag.httpx.AsyncClient", return_value=client):
            response = asyncio.run(assistant_rag._request("GET", "/api/v1/documents"))
        self.assertEqual(response.json(), {"documents": []})
        self.assertEqual(seen["authorization"], "Bearer server-only")
        self.assertEqual(seen["accept"], "application/json")

    def test_read_only_shared_transport_rejects_mutation_before_connecting(self):
        with patch.object(assistant_rag.settings, "RAG_SHARED_READ_ONLY", True), \
             patch("app.routers.assistant_rag._config") as config:
            with self.assertRaises(HTTPException) as context:
                asyncio.run(assistant_rag._request("POST", "/api/v1/ingestions"))
            self.assertEqual(context.exception.status_code, 403)
            config.assert_not_called()

    def test_missing_config_is_explicit(self):
        with patch.object(assistant_rag.settings, "RAG_BASE_URL", ""), \
             patch.object(assistant_rag.settings, "RAG_SERVICE_TOKEN", ""):
            with self.assertRaises(Exception) as context:
                asyncio.run(assistant_rag._request("GET", "/api/v1/documents"))
        self.assertIn("知识库服务未配置", str(context.exception))

    def test_quality_gate_unavailable_stays_unavailable(self):
        transport = httpx.MockTransport(lambda request: httpx.Response(
            503, json={"detail": "document-quality-v3 report missing"},
        ))
        client = httpx.AsyncClient(transport=transport)
        with patch.object(assistant_rag.settings, "RAG_BASE_URL", "http://rag.test"), \
             patch.object(assistant_rag.settings, "RAG_SERVICE_TOKEN", "server-only"), \
             patch("app.routers.assistant_rag.httpx.AsyncClient", return_value=client):
            with self.assertRaises(HTTPException) as context:
                asyncio.run(assistant_rag._request("POST", "/api/v1/retrievals", json={"query": "test"}))
        self.assertEqual(context.exception.status_code, 503)
        self.assertEqual(context.exception.detail, "document-quality-v3 report missing")


if __name__ == "__main__":
    unittest.main()
