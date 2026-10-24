"""Batch lifecycle contract; opt-in PG uses synthetic SQL rows, no model calls."""
import asyncio
import hashlib
import os
import unittest
import uuid
from copy import deepcopy
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from sqlalchemy import event, update
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings
from app.document_quality import POLICY_VERSION, assess_pages
from app.document_store import utc_now
from app.evidence_context import prepare_windows
from app.evidence_validation import (EvidenceValidationBoundary, EvidenceValidationRequest,
    EvidenceValidationResponse, MAX_VALIDATION_BYTES, VALIDATION_PATH)
from app.main import app
import test_document_lifecycle as lifecycle
from app.reference_security import ReferencePrincipal


TOKEN = "synthetic-evidence-validation-token"
HEADERS = {"Authorization": "Bearer " + TOKEN}


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def descriptor(item):
    value = {"document_id": item["document_id"], "chunk_id": item["chunk_id"],
             "content_sha256": sha(item["content"])}
    excerpt = item.get("metadata", {}).get("excerpt")
    if excerpt:
        value["window"] = {key: excerpt[key] for key in (
            "parent_content_sha256", "parent_chars", "start_char", "end_char", "offset_unit")}
    return value


def request(*items, scope="business_rules"):
    return {"scope": scope, "evidence": list(items)}


class EvidenceValidationContractTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.token = patch.object(settings, "SERVICE_TOKEN", TOKEN)
        self.token.start()
        self.addCleanup(self.token.stop)
        self.item = {"document_id": str(uuid.uuid4()), "chunk_id": str(uuid.uuid4()), "content_sha256": "a" * 64}

    def test_requires_authentication_and_reports_actual_capability(self):
        with patch("app.backend_api.postgres_engine") as engine:
            for headers in ({}, {"Authorization": "Bearer invalid"}):
                response = self.client.post(VALIDATION_PATH, json=request(self.item), headers=headers)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["cache-control"], "no-store")
            engine.assert_not_called()
        for kind, expected in (("postgres", True), ("ragflow", False)):
            with patch("app.main.engine_kind", return_value=kind):
                response = self.client.get("/api/v1/capabilities", headers=HEADERS)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["evidence_validation"], expected)

    def test_strict_descriptors_reject_external_private_and_malformed_batches(self):
        bad = [request(), request(*([self.item] * 21)), request(self.item, scope="task_documents"),
               {"evidence": [self.item]}, {**request(self.item), "actor": "admin"}]
        for changes in ({"document_id": "pkulaw:external"}, {"chunk_id": "web:external"},
                        {"document_id": 42}, {"chunk_id": str(uuid.uuid4()).replace("-", "")},
                        {"content_sha256": "Z" * 64}, {"content": "untrusted plaintext"}):
            bad.append(request({**self.item, **changes}))
        window = {"parent_content_sha256": "b" * 64, "parent_chars": 10,
                  "start_char": 1, "end_char": 5, "offset_unit": "unicode_codepoint"}
        for changes in ({"start_char": True}, {"start_char": -1}, {"start_char": 5}, {"end_char": 11},
                        {"parent_chars": "10"}, {"offset_unit": "utf16"}, {"parent_content_sha256": "bad"},
                        {"url": "https://untrusted.invalid"}):
            bad.append(request({**self.item, "window": {**window, **changes}}))
        with patch("app.backend_api.postgres_engine") as engine:
            for payload in bad:
                with self.subTest(payload=payload):
                    response = self.client.post(VALIDATION_PATH, json=payload, headers=HEADERS)
                    self.assertEqual(response.status_code, 422)
                    self.assertEqual(response.headers["cache-control"], "no-store")
            engine.assert_not_called()

    def test_order_duplicates_backend_failure_and_unsupported_engine_are_explicit(self):
        result = EvidenceValidationResponse(all_current=False, checked_at=utc_now(),
            results=[{"index": 0, "status": "current"}, {"index": 1, "status": "unavailable_or_changed"}])
        with patch("app.backend_api.postgres_engine") as engine:
            engine.return_value.validate_evidence.return_value = result
            response = self.client.post(VALIDATION_PATH, json=request(self.item, self.item), headers=HEADERS)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["results"][1]["index"], 1)
            self.assertNotIn("document_id", response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(len(engine.return_value.validate_evidence.call_args.args[0].evidence), 2)
            engine.return_value.validate_evidence.side_effect = SQLAlchemyError("SYNTHETIC-PRIVATE-DB-DETAIL")
            failed = self.client.post(VALIDATION_PATH, json=request(self.item), headers=HEADERS)
            self.assertEqual(failed.status_code, 503)
            self.assertEqual(failed.headers["cache-control"], "no-store")
            self.assertNotIn("SYNTHETIC-PRIVATE", failed.text)
            self.assertNotIn("all_current", failed.text)
        with patch("app.backend_api.engine_kind", return_value="ragflow"), patch("app.backend_api.get_engine") as engine:
            response = self.client.post(VALIDATION_PATH, json=request(self.item), headers=HEADERS)
            self.assertEqual(response.status_code, 503)
            engine.assert_not_called()

    def test_actual_chunked_bytes_are_bounded_before_json_parsing(self):
        too_large = self.client.post(VALIDATION_PATH, content=b" " * (MAX_VALIDATION_BYTES + 1), headers=HEADERS)
        self.assertEqual(too_large.status_code, 413)
        self.assertEqual(too_large.headers["cache-control"], "no-store")
        self.assertEqual(too_large.headers["x-rag-contract-version"], "1.5.0")

        async def run(size):
            sent, bodies = [], []
            frames = iter([{"type": "http.request", "body": b"a" * 16384, "more_body": True},
                           {"type": "http.request", "body": b"b" * (size - 16384), "more_body": False}])
            async def receive():
                return next(frames)
            async def send(message):
                sent.append(message)
            async def downstream(scope, receive, send):
                bodies.append((await receive())["body"])
                await send({"type": "http.response.start", "status": 200, "headers": []})
                await send({"type": "http.response.body", "body": b"ok"})
            await EvidenceValidationBoundary(downstream)({"type": "http", "method": "POST", "path": VALIDATION_PATH}, receive, send)
            return sent, bodies
        sent, bodies = asyncio.run(run(MAX_VALIDATION_BYTES))
        self.assertEqual(sent[0]["status"], 200)
        self.assertEqual(len(bodies[0]), MAX_VALIDATION_BYTES)
        sent, bodies = asyncio.run(run(MAX_VALIDATION_BYTES + 1))
        self.assertEqual(sent[0]["status"], 413)
        self.assertFalse(bodies)


@unittest.skipUnless(os.environ.get("HBCN_TEST_POSTGRES") == "1", "opt-in for isolated evidence-validation PostgreSQL schema")
class EvidenceValidationPostgresTests(unittest.TestCase):
    setUp = lifecycle.DocumentLifecyclePostgresTests.setUp
    drop_schema = lifecycle.DocumentLifecyclePostgresTests.drop_schema
    add_chunk = lifecycle.DocumentLifecyclePostgresTests.add_chunk

    def ready(self, content="合成依据：金额 USD 5000 不得直接修改。"):
        row = self.store.create("synthetic-" + uuid.uuid4().hex + ".txt", "business_rules",
                                (content + str(uuid.uuid4())).encode(), "text/plain")[0]
        item = self.add_chunk(row["id"], content=content)
        self.store.set_stage(row["id"], "ready", "synthetic ready fixture", state="ready")
        return self.store.get(row["id"]), item

    def check(self, *items, scope="business_rules"):
        return self.service.validate_evidence(EvidenceValidationRequest.model_validate(request(*items, scope=scope)))

    def test_full_and_unicode_windows_exact_hashes_pairing_and_single_data_select(self):
        content = "金额 USD 5000😀；不得直接修改。" * 300
        row, item = self.ready(content)
        windows, _ = prepare_windows([item], max_windows=20)
        self.assertGreater(len(windows), 1)
        values = [descriptor(item), *map(descriptor, windows)]
        values.extend([deepcopy(values[1]), {**descriptor(item), "content_sha256": "0" * 64},
                       {**descriptor(item), "document_id": str(uuid.uuid4())},
                       {**descriptor(item), "chunk_id": str(uuid.uuid4())}])
        altered = deepcopy(values[1])
        altered["window"]["parent_content_sha256"] = "0" * 64
        values.append(altered)
        altered = deepcopy(values[1])
        altered["window"]["parent_chars"] += 1
        values.append(altered)
        altered = deepcopy(values[1])
        altered["window"]["start_char"] += 1
        values.append(altered)
        statements = []
        def observe(connection, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT") and "chunks" in statement:
                statements.append(statement)
        event.listen(self.engine, "before_cursor_execute", observe)
        try:
            result = self.check(*values)
        finally:
            event.remove(self.engine, "before_cursor_execute", observe)
        self.assertEqual(len(statements), 1)
        expected = len(windows) + 2  # full parent, all windows, duplicate first window
        self.assertEqual([value.status for value in result.results],
                         ["current"] * expected + ["unavailable_or_changed"] * 6)
        self.assertEqual([value.index for value in result.results], list(range(len(values))))
        self.assertFalse(result.all_current)
        self.assertIsNotNone(result.checked_at.tzinfo)
        self.assertTrue(self.check(*values[:expected], scope="all").all_current)
        self.assertFalse(self.check(descriptor(item), scope="law").all_current)
        self.assertEqual(self.service.current_evidence([item, windows[0]]), [item, windows[0]])
        invalid_window = deepcopy(windows[0])
        invalid_window["metadata"]["excerpt"]["parent_chunk_id"] = str(uuid.uuid4())
        self.assertEqual(self.service.current_evidence([invalid_window]), [])
        # Same IDs but a changed suffix must invalidate even an unchanged early window.
        with self.engine.begin() as connection:
            connection.execute(update(self.chunks).where(self.chunks.c.document_id == row["id"]).values(content=content + "例外"))
        self.assertFalse(self.check(descriptor(item), descriptor(windows[0])).all_current)
        self.assertTrue(all(value.status == "unavailable_or_changed" for value in self.check(*values[:2]).results))
        self.assertEqual(self.service.current_evidence([item, windows[0]]), [])
        self.service.vectors.assert_not_called()
        self.assertFalse(self.service.vectors.method_calls)

    def test_current_quality_scope_and_model_gates_share_one_batch(self):
        entries = []
        for case in ("valid", "hidden", "chunk_model", "document_model", "chunk_scope", "document_scope",
                     "processing", "old_policy", "unapproved", "approved", "stale_approval"):
            row, item = self.ready()
            entries.append(descriptor(item))
            doc_changes, chunk_changes = {}, {}
            if case == "hidden": chunk_changes["searchable"] = False
            if case == "chunk_model": chunk_changes["embedding_model"] = "obsolete-synthetic-model"
            if case == "document_model": doc_changes["embedding_model"] = "obsolete-synthetic-model"
            if case == "chunk_scope": chunk_changes["scope"] = "law"
            if case == "document_scope": doc_changes["scope"] = "task_documents"
            if case == "processing": doc_changes["state"] = "processing"
            if case in {"old_policy", "unapproved", "approved", "stale_approval"}:
                report = assess_pages([{"page": 1, "text": item["content"], "extraction": {"method": "ocr_service"}}])
                self.assertEqual(report["status"], "quality_review")
                provenance = {"quality_report": report}
                if case == "old_policy": report["policy_version"] = "obsolete-synthetic-policy"
                if case in {"approved", "stale_approval"}:
                    provenance["quality_approval"] = {"decision": "approve", "policy_version": POLICY_VERSION,
                        "source_sha256": row["sha256"], "parsed_sha256": report["parsed_sha256"],
                        "report_sha256": report["report_sha256"] if case == "approved" else "0" * 64}
                doc_changes["provenance"] = provenance
            with self.engine.begin() as connection:
                if doc_changes:
                    connection.execute(update(self.store.table).where(self.store.table.c.id == row["id"]).values(**doc_changes))
                if chunk_changes:
                    connection.execute(update(self.chunks).where(self.chunks.c.document_id == row["id"]).values(**chunk_changes))
        result = self.check(*entries)
        self.assertEqual([value.index for value in result.results if value.status == "current"], [0, 9])
        self.assertFalse(result.all_current)
        self.assertFalse(self.service.vectors.method_calls)

    def test_actual_http_withdraw_recheck_and_content_changes_invalidate_prior_descriptors(self):
        row, item = self.ready()
        other, other_item = self.ready()
        self.service.executor = Mock()  # Do not execute an ingest job or a model.
        with patch.object(settings, "SERVICE_TOKEN", TOKEN), patch("app.backend_api.postgres_engine", return_value=self.service):
            client = TestClient(app)
            try:
                payload = request(descriptor(item), descriptor(other_item))
                before = client.post(VALIDATION_PATH, json=payload, headers=HEADERS)
                self.assertEqual(before.status_code, 200)
                self.assertTrue(before.json()["all_current"])
                withdrawn = client.post(f'/api/v1/documents/{row["id"]}/withdraw',
                    json={"expected_sha256": row["sha256"], "reason": "incorrect"}, headers=HEADERS)
                self.assertEqual(withdrawn.status_code, 200)
                actor = ReferencePrincipal("synthetic-reviewer", frozenset({"business_rules"}), frozenset({"reviewer"}))
                rechecked = self.service.recheck_quality(other["id"], other["sha256"], actor)
                self.assertEqual(rechecked["state"], "queued")
                after = client.post(VALIDATION_PATH, json=payload, headers=HEADERS)
                self.assertEqual(after.status_code, 200)
                self.assertEqual(after.headers["cache-control"], "no-store")
                self.assertFalse(after.json()["all_current"])
                self.assertEqual({entry["status"] for entry in after.json()["results"]}, {"unavailable_or_changed"})
                self.assertEqual(set(after.json()), {"all_current", "checked_at", "results"})
                self.assertNotIn("USD", after.text)
                self.assertTrue(before.json()["all_current"])  # Old reply is not a lease.
                self.assertFalse(self.service.vectors.method_calls)
            finally:
                client.close()

    def test_graph_source_change_before_assessment_is_not_reported_as_model_outage(self):
        from app.answer_graph import build_answer_graph
        from app.evidence_assessment import assess_context

        row, item = self.ready()
        runtime = Mock()
        runtime.complete.return_value = '{"intent":"rule","queries":[]}'
        def change_before_assessment(**kwargs):
            with self.engine.begin() as connection:
                connection.execute(update(self.chunks).where(self.chunks.c.document_id == row["id"])
                                   .values(content=item["content"] + " 当前版本增加例外条件。"))
            return assess_context(**kwargs)
        with patch("app.answer_graph.assess_context", side_effect=change_before_assessment):
            result = build_answer_graph(self.service, runtime).invoke(
                {"query": "金额不符如何核查？", "scope": "business_rules", "top_k": 5})["result"]
        self.assertEqual(result["stop_reason"], "source_withdrawn")
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["answer_verification"]["status"], "source_withdrawn")
        self.assertEqual(result["context_coverage"]["status"], "invalidated_by_source_change")
        self.assertIn("发生变化", result["answer"])
        runtime.complete.assert_called_once()  # Only synthetic planning; no stale text reaches model.
        self.service.vectors.similarity_search_with_score.assert_called_once()


if __name__ == "__main__":
    unittest.main()
