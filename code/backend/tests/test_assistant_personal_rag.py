"""Offline authenticated personal-library boundary regression; no providers."""
import asyncio
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
from pydantic import SecretStr
from starlette.datastructures import UploadFile

from app.assistant_knowledge import query_business_knowledge
from app.assistant_rag_scope import personal_config, personal_settings, NAMESPACE_CONTRACT
from app.routers import assistant_rag
from app.security import get_current_user
from app.models import Role

DOC = "11111111-1111-4111-8111-111111111111"
CHUNK = "22222222-2222-4222-8222-222222222222"


class PersonalRagTests(unittest.TestCase):
    def setUp(self):
        for name, value in [("ASSISTANT_PERSONAL_RAG_BASE_URL", "http://personal.test"),
                            ("ASSISTANT_PERSONAL_RAG_TOKEN", SecretStr("private-service-test"))]:
            p = patch.object(personal_settings, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_proxy(self, call, handler):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch("app.routers.assistant_rag.httpx.AsyncClient", return_value=client):
            return asyncio.run(call())

    def scoped_response(self, request, body, status=200):
        return httpx.Response(status, json=body, headers={
            "X-RAG-Namespace": request.headers["X-RAG-Namespace"],
            "X-RAG-Namespace-Contract": NAMESPACE_CONTRACT,
            "X-RAG-Contract-Version": "1.2.0"})

    def test_direct_retrieval_uses_chat_retrieval_budget_and_keeps_empty_results(self):
        seen = []
        def handler(request):
            seen.append(request)
            if request.url.path.endswith("/namespace"):
                return self.scoped_response(request, {"contract": NAMESPACE_CONTRACT})
            self.assertEqual(json.loads(request.content)["scope"], "business_rules")
            return self.scoped_response(request, {"sources": [], "evidence_status": "insufficient"})
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch.object(assistant_rag.settings, "RAG_REQUEST_TIMEOUT", 30), patch.object(
            assistant_rag.settings, "ASSISTANT_RAG_REQUEST_TIMEOUT", 300), patch(
            "app.routers.assistant_rag.httpx.AsyncClient", return_value=client) as factory:
            result = asyncio.run(assistant_rag.retrieval(
                {"query": "资料范围", "scope": "business_rules"}, SimpleNamespace(id=41)))
        factory.assert_called_once_with(timeout=300)
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["evidence_status"], "insufficient")
        self.assertEqual(len(seen), 2)
        self.assertTrue(all(r.url.host == "personal.test" for r in seen))

    def test_retrieval_timeout_is_not_reported_as_disconnected(self):
        def handler(request):
            if request.url.path.endswith("/namespace"):
                return self.scoped_response(request, {"contract": NAMESPACE_CONTRACT})
            raise httpx.ReadTimeout("private request data must stay hidden", request=request)
        with self.assertRaises(assistant_rag.HTTPException) as error:
            self.run_proxy(lambda: assistant_rag.retrieval(
                {"query": "资料范围"}, SimpleNamespace(id=41)), handler)
        self.assertEqual(error.exception.status_code, 504)
        self.assertIn("超时", error.exception.detail)
        self.assertNotIn("private", error.exception.detail)

    def test_legacy_service_cannot_receive_an_upload(self):
        seen = []
        def handler(request):
            seen.append((request.method, request.url.path))
            return httpx.Response(200, json={"contract": NAMESPACE_CONTRACT})  # no isolation proof
        with self.assertRaises(assistant_rag.HTTPException) as error:
            self.run_proxy(lambda: assistant_rag.ingest(
                UploadFile(io.BytesIO(b"private"), filename="private.txt"),
                "law", SimpleNamespace(id=41)), handler)
        self.assertEqual(error.exception.status_code, 503)
        self.assertEqual(seen, [("GET", "/api/v1/namespace")])

    def test_each_user_has_distinct_stable_identity_without_exposing_user_id(self):
        _, a = personal_config(41)
        _, again = personal_config(41)
        _, b = personal_config(42)
        self.assertEqual(a["X-RAG-Namespace"], again["X-RAG-Namespace"])
        self.assertNotEqual(a["X-RAG-Namespace"], b["X-RAG-Namespace"])
        self.assertRegex(a["X-RAG-Namespace"], r"^u_[a-f0-9]{32}$")

    def test_duplicate_receipt_stays_reused_and_status_url_is_authenticated(self):
        def handler(request):
            if request.url.path.endswith("/namespace"):
                return self.scoped_response(request, {"contract": NAMESPACE_CONTRACT})
            self.assertEqual(request.method, "POST")
            self.assertIn(b"business_rules", request.content)
            return self.scoped_response(request, {"document": {"id": DOC, "state": "failed"},
                "created": False, "status_url": "/api/v1/documents/" + DOC}, 202)
        result = self.run_proxy(lambda: assistant_rag.ingest(
            UploadFile(io.BytesIO(b"already present"), filename="rules.txt"),
            "business_rules", SimpleNamespace(id=41)), handler)
        self.assertFalse(result["created"])
        self.assertEqual(result["document"]["state"], "failed")
        self.assertEqual(result["status_url"], f"/api/assistant/v1/rag/documents/{DOC}")

    def test_retry_foreign_document_uses_requesting_identity_and_preserves_404(self):
        namespace = personal_config(42)[1]["X-RAG-Namespace"]
        def handler(request):
            self.assertEqual(request.headers["X-RAG-Namespace"], namespace)
            if request.url.path.endswith("/namespace"):
                return self.scoped_response(request, {"contract": NAMESPACE_CONTRACT})
            return self.scoped_response(request, {"detail": "文档不存在"}, 404)
        with self.assertRaises(assistant_rag.HTTPException) as error:
            self.run_proxy(lambda: assistant_rag.retry(DOC, SimpleNamespace(id=42)), handler)
        self.assertEqual(error.exception.status_code, 404)

    def test_foreign_namespace_response_is_rejected(self):
        def handler(request):
            if request.url.path.endswith("/namespace"):
                return self.scoped_response(request, {"contract": NAMESPACE_CONTRACT})
            return httpx.Response(200, json={"documents": [{"id": DOC}]}, headers={
                "X-RAG-Namespace": "u_" + "0" * 32,
                "X-RAG-Namespace-Contract": NAMESPACE_CONTRACT})
        with self.assertRaises(assistant_rag.HTTPException) as error:
            self.run_proxy(lambda: assistant_rag.documents(SimpleNamespace(id=41)), handler)
        self.assertEqual(error.exception.status_code, 503)

    def test_citation_routes_never_trust_upstream_external_urls(self):
        value = assistant_rag._source_links({"sources": [{"document_id": DOC,
            "chunk_id": CHUNK, "page": None, "source_url": "https://untrusted.example/"}]})
        item = value["sources"][0]
        self.assertEqual(item["source_url"], f"/api/assistant/v1/rag/documents/{DOC}/source")
        self.assertEqual(item["reader_url"], f"/api/assistant/v1/rag/documents/{DOC}/content?chunk_id={CHUNK}")
        self.assertIsNone(item["page"])

    def test_personal_quality_view_needs_no_public_curator_key(self):
        def handler(request):
            if request.url.path.endswith("/namespace"):
                return self.scoped_response(request, {"contract": NAMESPACE_CONTRACT})
            self.assertTrue(request.url.path.endswith("/content"))
            self.assertNotIn("X-Document-Review-Key", request.headers)
            return self.scoped_response(request, {"document": {"id": DOC, "quality": {"review_status": "pending"}},
                                                   "pages": [{"page": 1, "text": "待核实"}]})
        result = self.run_proxy(lambda: assistant_rag.quality(DOC, SimpleNamespace(id=41)), handler)
        self.assertEqual(result["document"]["quality"]["review_status"], "pending")
        self.assertEqual(result["pages"][0]["page"], 1)

    def test_personal_chat_retrieval_searches_all_private_classifications(self):
        seen = []
        def handler(request):
            seen.append(request)
            if request.url.path.endswith("/namespace"):
                return self.scoped_response(request, {"contract": NAMESPACE_CONTRACT})
            body = json.loads(request.content)
            self.assertEqual(body["scope"], "all")
            self.assertEqual(body["sources"], ["knowledge_base"])
            self.assertNotIn("user_id", body)
            return self.scoped_response(request, {"scope": "all", "evidence_status": "insufficient",
                "sources": [{"content": "法规原文", "document_id": DOC, "document_name": "法规.pdf",
                             "chunk_id": CHUNK, "page": 3, "metadata": {"scope": "law"}}]})
        client = httpx.Client(transport=httpx.MockTransport(handler))
        with patch("app.assistant_rag_scope.httpx.Client", return_value=client):
            result = query_business_knowledge("适用规则？", user_id=41)
        self.assertEqual(result["evidence"][0]["metadata"]["scope"], "law")
        self.assertEqual(result["evidence"][0]["page"], 3)
        self.assertEqual(len(seen), 2)

    def test_toggle_boolean_is_strict_and_both_business_roles_use_own_identity(self):
        application = FastAPI()
        application.include_router(assistant_rag.router)
        application.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=41, role=Role.REVIEWER)
        with TestClient(application) as client:
            response = client.put(f"/api/assistant/v1/rag/documents/{DOC}/retrieval",
                json={"enabled": "false", "expected_sha256": "a" * 64})
            self.assertEqual(response.status_code, 422)
            application.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=42, role=Role.OPERATOR)
            from unittest.mock import AsyncMock
            upstream = httpx.Response(200, json={"documents": []})
            with patch('app.routers.assistant_rag._request', new=AsyncMock(return_value=upstream)) as request:
                self.assertEqual(client.get("/api/assistant/v1/rag/documents").status_code, 200)
                request.assert_awaited_once_with('GET', '/api/v1/documents', user_id=42)


if __name__ == "__main__":
    unittest.main()
