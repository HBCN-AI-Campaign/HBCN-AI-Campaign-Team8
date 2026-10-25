"""Offline regression for local PDF candidate ingestion and status/source contracts."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.backend_api import router
from app.engine import LocalEngine
from app.local_store import LocalVectorStore
from app.ragflow import RAGFlowError


class LocalIngestionContractTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.engine = LocalEngine.__new__(LocalEngine)
        self.engine.store = LocalVectorStore(Path(self.folder.name) / "test.sqlite3")
        self.engine.ocr = Mock()
        self.engine.ocr.extract.return_value = {
            "text": "境外贷款用途应与合同约定一致。", "via_ocr": True,
            "method": "hsbc_cloud_paddle_ocr", "error": None,
        }
        self.engine.embedding = Mock()
        self.engine.embedding.embed.side_effect = lambda texts: [[1.0, 0.0] for _ in texts]
        self.engine.embedding.embed_one.return_value = [1.0, 0.0]
        application = FastAPI()
        application.include_router(router)
        self.client = TestClient(application)
        self.patches = [patch("app.backend_api.engine_kind", return_value="local"),
                        patch("app.backend_api.get_engine", return_value=self.engine)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        self.client.close()
        for item in reversed(self.patches):
            item.stop()
        self.folder.cleanup()

    def test_pdf_ocr_candidate_is_stored_and_status_matches_receipt_and_list(self):
        response = self.client.post("/api/v1/ingestions", files={"file": ("policy.pdf", b"synthetic-pdf", "application/pdf")})
        self.assertEqual(response.status_code, 202, response.text)
        receipt = response.json()
        document = receipt["document"]
        self.assertEqual(document["ingestion_status"], "ready_with_quality_warning")
        self.assertEqual(document["quality"]["review_status"], "pending")
        self.assertTrue(document["retrievable"])
        self.assertFalse(document["source_available"])
        self.assertFalse(document["quality_review_supported"])
        self.assertEqual(self.client.get(receipt["status_url"]).json(), document)
        self.assertEqual(self.engine.store.list_documents(), [document])
        hits = self.engine.retrieve(query="贷款用途", scope="business_rules", top_k=3)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["metadata"]["quality_review_status"], "pending")
        content = self.client.get(receipt["status_url"] + "/content", params={"chunk_id": hits[0]["chunk_id"]})
        self.assertEqual(content.status_code, 200)
        self.assertIn("合同约定", content.json()["focus"]["text"])
        self.assertEqual(self.client.get(receipt["status_url"] + "/source").status_code, 404)
        self.assertEqual(self.client.post(receipt["status_url"] + "/retry").status_code, 409)
        self.assertEqual(self.client.get(receipt["status_url"] + "/content", params={"chunk_id": "999"}).status_code, 404)
        with patch("app.main._retrieve_evidence", return_value=hits):
            result = self.client.post("/api/v1/retrievals", json={"query": "贷款用途", "scope": "business_rules"})
        self.assertEqual(result.status_code, 200, result.text)
        payload = result.json()
        self.assertEqual(len(payload["sources"]), 1)
        self.assertEqual(payload["evidence_status"], "insufficient")
        self.assertFalse(payload["context_coverage"]["input_complete"])
        self.assertTrue(any("OCR" in warning for warning in payload["warnings"]))

    def test_invalid_text_remains_excluded_before_embedding(self):
        self.engine.ocr.extract.return_value["text"] = "错误\ufffd文本"
        with self.assertRaises(RAGFlowError):
            self.engine.upload(scope="business_rules", filename="bad.pdf", content=b"synthetic")
        self.engine.embedding.embed.assert_not_called()
        self.assertEqual(self.engine.store.list_documents(), [])

    def test_text_ingestion_has_complete_status_without_claiming_source_saved(self):
        self.engine.ocr.extract.return_value.update(method="text_decode", via_ocr=False)
        response = self.client.post("/api/v1/ingestions", files={"file": ("policy.txt", b"text", "text/plain")})
        self.assertEqual(response.json()["document"]["ingestion_status"], "complete")
        self.assertFalse(response.json()["document"]["source_available"])

    def test_low_confidence_ocr_is_not_promoted_to_warning_only_candidate(self):
        self.engine.ocr.extract.return_value["ocr_blocks"] = [{"score": 0.4} for _ in range(10)]
        with self.assertRaises(RAGFlowError):
            self.engine.upload(scope="business_rules", filename="unclear.pdf", content=b"synthetic")
        self.engine.embedding.embed.assert_not_called()
        self.assertEqual(self.engine.store.list_documents(), [])

    def test_unknown_and_nonlocal_ids_return_not_found(self):
        for document_id in ("999", "not-a-local-id"):
            self.assertEqual(self.client.get(f"/api/v1/documents/{document_id}").status_code, 404)

    def test_readiness_checks_storage_without_external_calls(self):
        result = self.client.get('/api/v1/ready')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['storage'], 'ready')
        self.engine.embedding.embed.assert_not_called()
        self.engine.embedding.embed_one.assert_not_called()
        with patch.object(self.engine.store, 'readiness', side_effect=RuntimeError('offline')):
            self.assertEqual(self.client.get('/api/v1/ready').status_code, 503)

    def test_old_sqlite_schema_is_migrated_without_removing_existing_documents(self):
        path = Path(self.folder.name) / "old.sqlite3"
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("CREATE TABLE documents(id INTEGER PRIMARY KEY, name TEXT NOT NULL, scope TEXT NOT NULL, created_at TEXT NOT NULL)")
            connection.execute("INSERT INTO documents VALUES (1, 'old.txt', 'business_rules', '2026-10-25')")
            connection.commit()
        store = LocalVectorStore(path)
        self.assertEqual(store.get_document("1")["name"], "old.txt")
        self.assertEqual(store.get_document("1")["quality"]["review_status"], "pending")


if __name__ == "__main__":
    unittest.main()
