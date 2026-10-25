import asyncio
import unittest
from unittest.mock import patch

import httpx

from app.routers import assistant_rag


class AssistantRagProxyTest(unittest.TestCase):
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

    def test_missing_config_is_explicit(self):
        with patch.object(assistant_rag.settings, "RAG_BASE_URL", ""), \
             patch.object(assistant_rag.settings, "RAG_SERVICE_TOKEN", ""):
            with self.assertRaises(Exception) as context:
                asyncio.run(assistant_rag._request("GET", "/api/v1/documents"))
        self.assertIn("知识库服务未配置", str(context.exception))


if __name__ == "__main__":
    unittest.main()
