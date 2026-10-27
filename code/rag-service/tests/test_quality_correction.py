"""Source-bound OCR text corrections; synthetic sources and isolated PG only."""
import hashlib
import json
import os
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import event, select, update

from app.config import settings
from app.document_quality import QualityCorrection
from app.document_store import DocumentConflict
from app.main import app
from app.reference_security import ReferenceForbidden, ReferencePrincipal
import test_quality_review as quality


class QualityCorrectionValidationTests(unittest.TestCase):
    def payload(self, **changes):
        return {"expected_sha256": "a" * 64, "expected_parsed_sha256": "b" * 64,
            "expected_report_sha256": "c" * 64, "reason": "ocr_text",
            "edits": [{"unit_index": 0, "text": "USD 5000 不得变更。"}], **changes}

    def test_rejects_forged_metadata_identity_duplicates_and_oversized_edits(self):
        for changes in [
            {"actor": "admin"}, {"decision": "approve"},
            {"edits": [{"unit_index": True, "text": "x"}]},
            {"edits": [{"unit_index": 0, "text": "x", "page": 99}]},
            {"edits": [{"unit_index": 0, "text": "x"}, {"unit_index": 0, "text": "y"}]},
            {"edits": [{"unit_index": n, "text": "x"} for n in range(51)]},
            {"edits": [{"unit_index": 0, "text": "x" * 100001}]},
            {"edits": [{"unit_index": n, "text": "x" * 100000} for n in range(3)]},
        ]:
            with self.subTest(fields=list(changes)), self.assertRaises(ValidationError):
                QualityCorrection.model_validate(self.payload(**changes))
        value = QualityCorrection.model_validate(self.payload())
        self.assertEqual(value.edits[0].text, "USD 5000 不得变更。")


@unittest.skipUnless(os.environ.get("HBCN_TEST_POSTGRES") == "1", "opt-in for isolated correction PostgreSQL schema")
class QualityCorrectionPostgresTests(unittest.TestCase):
    setUp = quality.QualityReviewPostgresTests.setUp
    drop_schema = quality.QualityReviewPostgresTests.drop_schema
    create = quality.QualityReviewPostgresTests.create
    pending = quality.QualityReviewPostgresTests.pending
    action = quality.QualityReviewPostgresTests.action

    def correction(self, row, text="金额 5000 USD 不得直接变更，请核对支付指令。", **changes):
        report = row["provenance"]["quality_report"]
        return QualityCorrection.model_validate({"expected_sha256": row["sha256"],
            "expected_parsed_sha256": report["parsed_sha256"], "expected_report_sha256": report["report_sha256"],
            "reason": "ocr_text", "edits": [{"unit_index": 0, "text": text}], **changes})

    def save(self, row, correction=None, actor=quality.REVIEWER):
        return self.store.correct_quality(row["id"], correction or self.correction(row), actor, self.chunks)

    def test_exact_snapshot_and_audit_preserve_old_text_without_public_or_index_leak(self):
        row = self.pending()
        old_pages = row["pages"]
        corrected = self.save(row)
        self.assertEqual(row["pages"], old_pages)
        self.assertEqual(corrected["state"], "quality_review")
        self.assertEqual(corrected["stage"], "quality_corrected")
        self.assertEqual(corrected["chunk_count"], 0)
        self.assertEqual(corrected["pages"][0]["page"], row["pages"][0]["page"])
        self.assertEqual(corrected["pages"][0]["extraction"]["method"], "ocr_service")
        self.assertEqual(corrected["pages"][1], row["pages"][1])
        self.assertIn("manual_text_correction", corrected["provenance"]["quality_report"]["review_reasons"])
        self.assertNotIn("quality_approval", corrected["provenance"])
        self.service.vectors.add_documents.assert_not_called()
        history = self.store.quality_corrections(row["id"])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["changes"][0]["before"], old_pages[0])
        self.assertEqual(history[0]["changes"][0]["after"], corrected["pages"][0])
        self.assertEqual(history[0]["actor"], quality.REVIEWER.subject)
        self.assertEqual(history[0]["source_sha256"], row["sha256"])
        self.assertEqual(history[0]["after_parsed_sha256"], corrected["provenance"]["quality_report"]["parsed_sha256"])
        self.assertNotIn("changes", self.store.public(corrected))
        self.assertNotIn(old_pages[0]["text"], json.dumps(self.store.public(corrected), ensure_ascii=False, default=str))
        with self.assertRaises(DocumentConflict):
            self.save(row)
        with self.assertRaises(DocumentConflict):
            self.store.review_quality(row["id"], self.action(row), quality.REVIEWER)
        self.assertEqual(self.service.retrieve(query="金额", scope="all", top_k=5), [])

    def test_conflicts_invalid_text_and_source_changes_are_atomic(self):
        row = self.pending()
        outsider = ReferencePrincipal("outsider", frozenset({"law"}), frozenset({"reviewer"}))
        with self.assertRaises(ReferenceForbidden):
            self.save(row, actor=outsider)
        invalid = [self.correction(row, "500\x000\ufffd"), self.correction(row, row["pages"][0]["text"]),
            self.correction(row, edits=[{"unit_index": 10, "text": "x"}]),
            self.correction(row, expected_report_sha256="0" * 64)]
        for request in invalid:
            with self.assertRaises(DocumentConflict):
                self.save(row, request)
        path = self.store.original_path(row["id"])
        original = path.read_bytes()
        path.write_bytes(b"tampered source")
        with self.assertRaises(DocumentConflict):
            self.save(row)
        path.unlink()
        with self.assertRaises(DocumentConflict):
            self.save(row)
        path.write_bytes(original)
        self.assertEqual(self.store.get(row["id"])["pages"], row["pages"])
        self.assertEqual(self.store.quality_corrections(row["id"]), [])

    def test_only_pending_or_rejected_current_policy_can_be_corrected(self):
        row = self.pending()
        for state in ["ready", "queued", "processing", "withdrawn", "quarantined", "failed"]:
            with self.engine.begin() as connection:
                connection.execute(update(self.store.table).where(self.store.table.c.id == row["id"]).values(state=state))
            with self.subTest(state=state), self.assertRaises(DocumentConflict):
                self.save(row)
        with self.engine.begin() as connection:
            connection.execute(update(self.store.table).where(self.store.table.c.id == row["id"]).values(state="quality_review"))
        old = {**row["provenance"]["quality_report"], "policy_version": "document-quality-v1"}
        self.store.set_stage(row["id"], "quality_review", "old policy", provenance={"quality_report": old})
        with self.assertRaises(DocumentConflict):
            self.save(row)
        self.store.set_stage(row["id"], "quality_review", "restore", provenance=row["provenance"])
        self.store.review_quality(row["id"], self.action(row, decision="reject", reason="incorrect", verified_units=[]), quality.REVIEWER)
        corrected = self.save(self.store.get(row["id"]))
        self.assertEqual(corrected["state"], "quality_review")
        self.assertNotIn("quality_review", corrected["provenance"])

    def test_concurrent_edit_only_one_wins_and_stale_chunks_are_hidden(self):
        row = self.pending()
        with self.engine.begin() as connection:
            connection.execute(self.chunks.insert().values(langchain_id=uuid.uuid4(), content="stale",
                document_id=row["id"], scope=row["scope"], embedding_model=settings.EMBEDDING_MODEL,
                searchable=True, langchain_metadata={}))
        barrier = threading.Barrier(2)
        def edit(text):
            barrier.wait(timeout=10)
            try:
                self.save(row, self.correction(row, text))
                return "saved"
            except DocumentConflict:
                return "conflict"
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(edit, text) for text in ("USD 5000 不得修改。", "USD 5000 必须核对。")]
            self.assertEqual(sorted(item.result(timeout=30) for item in futures), ["conflict", "saved"])
        self.assertEqual(len(self.store.quality_corrections(row["id"])), 1)
        with self.engine.connect() as connection:
            self.assertFalse(connection.execute(select(self.chunks.c.searchable)).scalar_one())

    def test_recheck_keeps_audit_and_explicit_new_approval_reuses_corrected_text(self):
        row = self.pending()
        corrected = self.save(row)
        self.store.review_quality(row["id"], self.action(corrected), quality.REVIEWER)
        def add(chunks, ids):
            with self.engine.begin() as connection:
                connection.execute(self.chunks.insert(), [{"langchain_id": uuid.UUID(key), "content": item.page_content,
                    "document_id": row["id"], "scope": row["scope"], "embedding_model": settings.EMBEDDING_MODEL,
                    "searchable": False, "langchain_metadata": item.metadata} for key, item in zip(ids, chunks)])
        self.service.vectors.add_documents.side_effect = add
        with patch("app.postgres_engine.extract_pages", side_effect=AssertionError("must not repeat OCR")):
            self.service.process(row["id"])
        ready = self.store.get(row["id"])
        self.assertEqual(ready["state"], "ready")
        found = self.service.retrieve(query="支付指令", scope="all", top_k=5)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["content"], corrected["pages"][0]["text"])
        self.assertNotIn("changes", found[0]["metadata"])
        self.service.executor = Mock()
        self.service.recheck_quality(row["id"], row["sha256"], quality.REVIEWER)
        with patch("app.postgres_engine.extract_pages", return_value=row["pages"]):
            self.service.process(row["id"])
        self.assertEqual(self.store.quality_corrections(row["id"])[0]["changes"][0]["after"], corrected["pages"][0])
        self.assertEqual(self.store.get(row["id"])["state"], "quality_review")
        self.service.slots.release()  # executor mock owns the scheduled recheck slot

    def test_http_live_identity_scope_and_no_auto_approval_or_retry(self):
        row = self.pending()
        key = "synthetic-correction-key-" + "c" * 32
        registry = Path(self.folder.name) / "correction-principals.json"
        entry = {"subject": quality.REVIEWER.subject, "key_sha256": hashlib.sha256(key.encode()).hexdigest(),
            "namespaces": ["business_rules"], "roles": ["reviewer"],
            "valid_until": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
        def save(**changes):
            registry.write_text(json.dumps({"principals": [{**entry, **changes}]}), encoding="utf-8")
        save()
        headers = {"Authorization": "Bearer synthetic-correction-service", "X-Document-Review-Key": key}
        self.service.executor = Mock()
        with patch.object(settings, "SERVICE_TOKEN", "synthetic-correction-service"), \
             patch.object(settings, "RAG_DOCUMENT_REVIEW_PRINCIPALS_FILE", str(registry)), \
             patch("app.backend_api.postgres_engine", return_value=self.service), TestClient(app) as client:
            path = f'/api/v1/documents/{row["id"]}'
            payload = self.correction(row).model_dump()
            self.assertEqual(client.post(path + "/quality-correction", json=payload).status_code, 401)
            self.assertEqual(client.post(path + "/quality-correction", json=payload,
                headers={"Authorization": headers["Authorization"]}).status_code, 401)
            self.assertEqual(client.post(path + "/quality-correction", json={**payload, "actor": "admin"}, headers=headers).status_code, 422)
            save(namespaces=["law"])
            self.assertEqual(client.post(path + "/quality-correction", json=payload, headers=headers).status_code, 403)
            save(valid_until="2020-01-01T00:00:00Z")
            self.assertEqual(client.post(path + "/quality-correction", json=payload, headers=headers).status_code, 401)
            save()
            response = client.post(path + "/quality-correction", json=payload, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(response.json()["document"]["state"], "quality_review")
            self.assertEqual(response.json()["corrections"][0]["changes"][0]["before"], row["pages"][0])
            self.assertEqual(client.post(path + "/quality-correction", json=payload, headers=headers).status_code, 409)
            self.assertNotIn("corrections", client.get(path, headers=headers).json())
            self.service.executor.submit.assert_not_called()
            self.service.vectors.add_documents.assert_not_called()
            self.service.withdraw(row["id"], expected_sha256=row["sha256"], reason="incorrect")
            self.assertEqual(client.get(path + "/quality", headers=headers).status_code, 404)
            self.assertEqual(client.post(path + "/quality-correction", json=payload, headers=headers).status_code, 409)
        self.assertEqual(len(self.store.quality_corrections(row["id"])), 1)

    def test_audit_and_text_rollback_together_and_document_revision_limit_is_enforced(self):
        row = self.pending()
        def interrupt_after_audit(connection, cursor, statement, parameters, context, many):
            compiled = getattr(context, "compiled", None)
            if compiled is not None and getattr(compiled.statement, "table", None) is self.chunks:
                raise RuntimeError("synthetic failure after audit insert")
        event.listen(self.engine, "before_cursor_execute", interrupt_after_audit)
        try:
            with self.assertRaisesRegex(RuntimeError, "after audit insert"):
                self.save(row)
        finally:
            event.remove(self.engine, "before_cursor_execute", interrupt_after_audit)
        self.assertEqual(self.store.quality_corrections(row["id"]), [])
        self.assertEqual(self.store.get(row["id"]), row)
        corrected = self.save(row)
        example = self.store.quality_corrections(row["id"])[0]
        # Populate bounded synthetic history without 19 HTTP/model calls.
        with self.engine.begin() as connection:
            connection.execute(self.store.corrections.insert(), [{**example, "id": str(uuid.uuid4())} for _ in range(19)])
        with self.assertRaisesRegex(DocumentConflict, "修订上限"):
            self.save(corrected, self.correction(corrected, "USD 5000 不得修改，必须核对原件。"))
        self.assertEqual(len(self.store.quality_corrections(row["id"])), 20)
        self.assertEqual(self.store.get(row["id"]), corrected)
