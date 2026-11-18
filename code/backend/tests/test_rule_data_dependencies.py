import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.business_review.rule_data_dependencies import (
    DependencyUnavailable, load_rule_data_dependency,
)


DOCUMENT_ID = "7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc"
CONTENT_SHA = "d" * 64


class RuleDataDependencyTests(unittest.TestCase):
    def test_exact_published_sha_is_required_before_content_read(self):
        dependency = {"document_id": DOCUMENT_ID, "content_sha256": CONTENT_SHA,
            "purpose": "sanctions check", "applicability": "current review date"}
        with patch("app.assistant_rag_submissions.validate_published_document", return_value=None), \
             patch("app.assistant_rag_catalog.trusted_shared_document", return_value=None), \
             patch("app.database.SessionLocal") as session_local, \
             patch("app.business_review.rule_data_dependencies.httpx.get") as get:
            session_local.return_value.__enter__ = Mock()
            session_local.return_value.__exit__ = Mock(return_value=False)
            with self.assertRaisesRegex(DependencyUnavailable, "未发布"):
                load_rule_data_dependency(dependency, SimpleNamespace(documents=[]))
            get.assert_not_called()

    def test_historical_shared_exact_version_is_loaded_without_approval(self):
        dependency = {"document_id": DOCUMENT_ID, "content_sha256": CONTENT_SHA}
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        expected = {"document_id": DOCUMENT_ID, "content_sha256": CONTENT_SHA, "status": "loaded"}
        with patch("app.assistant_rag_submissions.validate_published_document", return_value=None), \
             patch("app.assistant_rag_catalog.trusted_shared_document",
                   return_value=SimpleNamespace(title="历史共享规则")) as trusted, \
             patch("app.database.SessionLocal", return_value=session), \
             patch("app.business_review.rule_data_dependencies._retrieve_bound_document",
                   return_value=expected) as retrieve:
            task = SimpleNamespace(documents=[])
            self.assertEqual(load_rule_data_dependency(dependency, task), expected)
            trusted.assert_called_once_with(session, DOCUMENT_ID, CONTENT_SHA)
            retrieve.assert_called_once_with(dependency, task, {}, DOCUMENT_ID, CONTENT_SHA, "历史共享规则")

    def test_shared_catalog_failure_is_reported_as_dependency_unavailable(self):
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        with patch("app.assistant_rag_submissions.validate_published_document", return_value=None), \
             patch("app.assistant_rag_catalog.trusted_shared_document", side_effect=ValueError("unconfigured")), \
             patch("app.database.SessionLocal", return_value=session):
            with self.assertRaisesRegex(DependencyUnavailable, "目录暂时无法读取"):
                load_rule_data_dependency({"document_id": DOCUMENT_ID, "content_sha256": CONTENT_SHA},
                                          SimpleNamespace(documents=[]))

    def test_exact_retrieval_checks_id_sha_and_returns_source_receipt(self):
        dependency = {"document_id": DOCUMENT_ID, "content_sha256": CONTENT_SHA,
            "purpose": "核对 Global Service sanctions", "applicability": "current review date"}
        submission = SimpleNamespace(title="制裁名单")
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        response = Mock()
        task = SimpleNamespace(documents=[SimpleNamespace(fields={
            "beneficiary": "Global Service", "beneficiary_country": "Bermuda"})])
        response.json.return_value = {"sources": [{"document_id": DOCUMENT_ID,
            "content_sha256": CONTENT_SHA, "document_name": "制裁名单", "page": 7,
            "chunk_id": "chunk-7", "content": "Global Service is listed as a designated party."}]}
        with patch("app.assistant_rag_submissions.validate_published_document", return_value=submission), \
             patch("app.database.SessionLocal", return_value=session), \
             patch("app.business_review.rule_data_dependencies.settings") as settings, \
             patch("app.business_review.rule_data_dependencies.httpx.post", return_value=response) as post:
            settings.RAG_BASE_URL = "http://rag.test"
            settings.RAG_SERVICE_TOKEN = "test-token"
            settings.ASSISTANT_RAG_REQUEST_TIMEOUT = 20
            result = load_rule_data_dependency(dependency, task)
        post.assert_called_once()
        self.assertIn("/api/v1/retrievals", post.call_args.args[0])
        body = post.call_args.kwargs["json"]
        self.assertEqual(body["document_ids"], [DOCUMENT_ID])
        self.assertIn(dependency["purpose"], body["query"])
        self.assertIn(dependency["applicability"], body["query"])
        self.assertIn("Global Service", body["query"])
        self.assertIn("Bermuda", body["query"])
        self.assertEqual(result["status"], "loaded")
        self.assertEqual(result["passages"][0]["page"], 7)
        self.assertEqual(result["passages"][0]["chunk_id"], "chunk-7")
        self.assertEqual(result["passages"][0]["text_sha256"], __import__("hashlib").sha256(
            result["passages"][0]["text"].encode()).hexdigest())

    def test_content_version_mismatch_is_not_used(self):
        dependency = {"document_id": DOCUMENT_ID, "content_sha256": CONTENT_SHA,
            "purpose": "lookup", "applicability": "current"}
        submission = SimpleNamespace(title="制裁名单")
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        response = Mock()
        response.json.return_value = {"sources": [{"document_id": DOCUMENT_ID,
            "content_sha256": "e" * 64, "page": 1, "chunk_id": "chunk-1", "content": "some content"}]}
        with patch("app.assistant_rag_submissions.validate_published_document", return_value=submission), \
             patch("app.database.SessionLocal", return_value=session), \
             patch("app.business_review.rule_data_dependencies.settings") as settings, \
             patch("app.business_review.rule_data_dependencies.httpx.post", return_value=response):
            settings.RAG_BASE_URL = "http://rag.test"
            settings.RAG_SERVICE_TOKEN = "test-token"
            settings.ASSISTANT_RAG_REQUEST_TIMEOUT = 20
            with self.assertRaisesRegex(DependencyUnavailable, "版本不匹配"):
                load_rule_data_dependency(dependency, SimpleNamespace(documents=[]))

    def test_retrieval_source_from_another_document_is_rejected(self):
        dependency = {"document_id": DOCUMENT_ID, "content_sha256": CONTENT_SHA,
            "purpose": "lookup", "applicability": "current"}
        submission = SimpleNamespace(title="制裁名单")
        session = Mock()
        session.__enter__ = Mock(return_value=session)
        session.__exit__ = Mock(return_value=False)
        response = Mock()
        response.json.return_value = {"sources": [{"document_id": "5f27ef56-1b3c-4a6f-9e20-b00a2619b2cc",
            "content_sha256": CONTENT_SHA, "page": 1, "content": "must not be used"}]}
        with patch("app.assistant_rag_submissions.validate_published_document", return_value=submission), \
             patch("app.database.SessionLocal", return_value=session), \
             patch("app.business_review.rule_data_dependencies.settings") as settings, \
             patch("app.business_review.rule_data_dependencies.httpx.post", return_value=response):
            settings.RAG_BASE_URL = "http://rag.test"
            settings.RAG_SERVICE_TOKEN = "test-token"
            settings.ASSISTANT_RAG_REQUEST_TIMEOUT = 20
            with self.assertRaisesRegex(DependencyUnavailable, "未绑定"):
                load_rule_data_dependency(dependency, SimpleNamespace(documents=[]))


if __name__ == "__main__":
    unittest.main()
