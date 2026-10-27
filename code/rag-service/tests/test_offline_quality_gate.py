import hashlib
import io
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from app.document_quality import POLICY_VERSION
from app.document_store import DocumentStore
from app.postgres_engine import PostgresEngine


class InMemoryDocumentStore:
    def __init__(self, row, source_path):
        self.row = row
        self.source_path = source_path
        self.stages = []

    def get(self, document_id):
        return self.row if document_id == self.row["id"] else None

    def original_path(self, document_id):
        return self.source_path

    def set_stage(self, document_id, stage, label, **values):
        self.stages.append(stage)
        self.row.update(values, stage=stage)
        self.row["events"].append({"stage": stage, "label": label})


class OfflineQualityGateTests(unittest.TestCase):
    def test_document_without_safe_page_is_retained_but_not_indexed(self):
        with TemporaryDirectory() as temp_dir:
            image = Image.new("RGB", (360, 140), "white")
            ImageDraw.Draw(image).text((12, 12), "SYNTHETIC SCAN", fill="black")
            pdf = io.BytesIO()
            image.save(pdf, format="PDF")
            image.close()
            source = pdf.getvalue()
            source_path = Path(temp_dir) / "synthetic-scan.pdf"
            source_path.write_bytes(source)

            now = datetime.now(timezone.utc)
            document_id = str(uuid.uuid4())
            row = {
                "id": document_id,
                "name": source_path.name,
                "scope": "law",
                "sha256": hashlib.sha256(source).hexdigest(),
                "embedding_model": "test-only",
                "state": "queued",
                "stage": "received",
                "content_type": "application/pdf",
                "size_bytes": len(source),
                "chunk_count": 0,
                "error": None,
                "pages": [],
                "provenance": {},
                "events": [],
                "created_at": now,
                "updated_at": now,
            }
            documents = InMemoryDocumentStore(row, source_path)
            vectors = Mock()
            engine = PostgresEngine.__new__(PostgresEngine)
            engine.documents = documents
            engine.vectors = vectors
            ocr_result = {
                "text": "",
                "error": None,
                "via_ocr": True,
                "method": "hsbc_cloud_paddle_ocr",
                "ocr_provider": "hsbc_cloud_paddle",
            }

            with patch("app.parsing.OCRClient.extract", return_value=ocr_result) as ocr:
                engine.process(document_id)

            public = DocumentStore.public(documents, row)
            report = row["provenance"]["quality_report"]
            self.assertEqual(ocr.call_count, 1)
            self.assertEqual(row["pages"][0]["extraction"]["method"], "hsbc_cloud_paddle_ocr")
            self.assertEqual(report["policy_version"], POLICY_VERSION)
            self.assertEqual(report["status"], "quarantined")
            self.assertIn("no_indexable_text", report["blockers"])
            self.assertEqual(public["state"], "quarantined")
            self.assertEqual(public["ingestion_status"], "stored_quarantined")
            self.assertFalse(public["retrievable"])
            self.assertEqual(public["run"], "DONE_WITH_WARNINGS")
            self.assertEqual(len(row["pages"]), 1, "keep parsed evidence for explanation and later repair")
            self.assertEqual(row["pages"][0]["text"], "")
            self.assertEqual(public["chunk_count"], 0)
            self.assertEqual(documents.stages, ["parsing", "quarantined"])
            vectors.add_documents.assert_not_called()


if __name__ == "__main__":
    unittest.main()
