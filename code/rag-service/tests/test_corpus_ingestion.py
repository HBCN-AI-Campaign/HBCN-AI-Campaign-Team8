"""Batch import must expose review stops and preserve IDs after failures."""
import hashlib
import importlib.util
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import httpx

spec = importlib.util.spec_from_file_location("rag_corpus_ingestion", Path(__file__).resolve().parents[1] / "scripts/ingest-corpus.py")
corpus = importlib.util.module_from_spec(spec)
spec.loader.exec_module(corpus)


class CorpusIngestionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.report = self.root / "run.json"

    def files(self, count):
        result = []
        for index in range(count):
            path = self.root / f"synthetic-{index}.txt"
            path.write_text(f"Synthetic input {index}", encoding="utf-8")
            result.append((path, {"scope": "business_rules"}))
        return result

    def document(self, selected, index, state):
        return {"id": str(index), "state": state, "sha256": hashlib.sha256(selected[index][0].read_bytes()).hexdigest(),
            "chunk_count": 1 if state == "ready" else 0, "quality": {"policy_version": "document-quality-v2"}}

    def test_preview_never_opens_http_client(self):
        with patch("sys.argv", ["ingest", "--source-root", str(self.root)]), \
                patch.object(corpus, "selected_files", return_value=self.files(1)), \
                patch.object(corpus.httpx, "Client") as client, redirect_stdout(io.StringIO()):
            corpus.main()
        client.assert_not_called()
        self.assertFalse(self.report.exists())

    def test_execution_requires_explicit_target_and_new_report_before_reading_files(self):
        self.report.write_text("previous evidence", encoding="utf-8")
        for extra in ([], ["--base-url", "http://rag.test", "--report", str(self.report)]):
            with self.subTest(extra=extra), patch("sys.argv", ["ingest", "--source-root", str(self.root), "--execute", *extra]), \
                    patch.object(corpus, "selected_files") as files, patch.object(corpus.httpx, "Client") as client, \
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                corpus.main()
            self.assertEqual(error.exception.code, 2)
            files.assert_not_called()
            client.assert_not_called()
        self.assertEqual(self.report.read_text(encoding="utf-8"), "previous evidence")

    def test_review_quarantine_failed_withdrawn_stop_promptly_and_continue_without_decisions(self):
        states = ["quality_review", "quarantined", "failed", "withdrawn", "ready"]
        selected = self.files(len(states))
        calls = []
        def handler(request):
            calls.append((request.method, request.url.path))
            if request.method == "POST":
                index = sum(method == "POST" for method, _ in calls) - 1
                return httpx.Response(202, json={"document": self.document(selected, index, "queued"), "created": True})
            index = int(request.url.path.rsplit("/", 1)[1])
            saved = json.loads(self.report.read_text(encoding="utf-8"))
            self.assertEqual(saved[-1]["id"], str(index), "accepted ID must survive before first poll")
            return httpx.Response(200, json=self.document(selected, index, states[index]))
        with httpx.Client(base_url="http://rag.test", transport=httpx.MockTransport(handler)) as client, \
                patch.object(corpus.time, "sleep") as sleep, redirect_stdout(io.StringIO()):
            report = corpus.ingest_selected(client, selected, self.report)
        self.assertEqual([item["state"] for item in report], states)
        self.assertEqual(len(calls), 10)
        self.assertTrue(all(path == "/api/v1/ingestions" for method, path in calls if method == "POST"))
        sleep.assert_not_called()

    def test_status_http_failure_keeps_accepted_id_stops_batch_and_hides_response_body(self):
        selected = self.files(2)
        calls = []
        def handler(request):
            calls.append(request.method)
            if request.method == "POST":
                return httpx.Response(202, json={"document": self.document(selected, 0, "queued"), "created": True})
            return httpx.Response(503, text="PRIVATE provider credential and source text")
        stream = io.StringIO()
        with httpx.Client(base_url="http://rag.test", transport=httpx.MockTransport(handler)) as client, redirect_stdout(stream):
            result = corpus.ingest_selected(client, selected, self.report)
        self.assertEqual(calls, ["POST", "GET"])
        saved = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual(saved[0]["id"], "0")
        self.assertEqual(result[0]["error_type"], "HTTPStatusError")
        self.assertNotIn("PRIVATE", stream.getvalue() + self.report.read_text(encoding="utf-8"))

    def test_upload_disconnect_records_uncertain_submission_hash_and_never_replays(self):
        selected = self.files(2)
        calls = []
        def handler(request):
            calls.append(request.method)
            checkpoint = json.loads(self.report.read_text(encoding="utf-8"))
            self.assertEqual(checkpoint[0]["state"], "submission_unknown")
            raise httpx.ReadTimeout("PRIVATE transport body", request=request)
        with httpx.Client(base_url="http://rag.test", transport=httpx.MockTransport(handler)) as client, redirect_stdout(io.StringIO()):
            report = corpus.ingest_selected(client, selected, self.report)
        self.assertEqual(calls, ["POST"])
        self.assertEqual(report[0]["state"], "submission_unknown")
        self.assertNotIn("id", report[0])
        self.assertEqual(report[0]["sha256"], hashlib.sha256(selected[0][0].read_bytes()).hexdigest())
        self.assertEqual(report[0]["error_type"], "ReadTimeout")

    def test_poll_deadline_bounds_each_request_and_does_not_wait_indefinitely(self):
        client = Mock()
        client.get.return_value.json.return_value = {"state": "processing"}
        with patch.object(corpus.time, "monotonic", side_effect=[0, 0, 2, 3]), \
                patch.object(corpus.time, "sleep") as sleep, self.assertRaises(TimeoutError):
            corpus.wait_for_document(client, "known-id", timeout=1)
        self.assertEqual(client.get.call_count, 1)
        self.assertEqual(client.get.call_args.kwargs["timeout"], 1)
        sleep.assert_called_once_with(0)

    def test_timeout_retains_id_in_report_without_upload_retry(self):
        selected = self.files(2)
        def handler(request):
            self.assertEqual(request.method, "POST")
            return httpx.Response(202, json={"document": self.document(selected, 0, "queued"), "created": True})
        with httpx.Client(base_url="http://rag.test", transport=httpx.MockTransport(handler)) as client, \
                patch.object(corpus, "wait_for_document", side_effect=TimeoutError()), redirect_stdout(io.StringIO()):
            report = corpus.ingest_selected(client, selected, self.report)
        self.assertEqual(len(report), 1)
        self.assertEqual(report[0]["id"], "0")
        self.assertEqual(report[0]["error_type"], "TimeoutError")

    def test_digest_mismatch_does_not_poll_or_continue(self):
        selected = self.files(2)
        def handler(request):
            self.assertEqual(request.method, "POST")
            document = {**self.document(selected, 0, "queued"), "sha256": "0" * 64}
            return httpx.Response(202, json={"document": document, "created": True})
        with httpx.Client(base_url="http://rag.test", transport=httpx.MockTransport(handler)) as client, redirect_stdout(io.StringIO()):
            report = corpus.ingest_selected(client, selected, self.report)
        self.assertEqual(len(report), 1)
        self.assertEqual(report[0]["error_type"], "ValueError")

    def test_cli_pending_report_is_not_success(self):
        with patch("sys.argv", ["ingest", "--source-root", str(self.root), "--execute", "--base-url", "http://rag.test", "--report", str(self.report)]), \
                patch.object(corpus.settings, "SERVICE_TOKEN", "synthetic-test"), \
                patch.object(corpus, "selected_files", return_value=self.files(1)), \
                patch.object(corpus.httpx, "Client"), \
                patch.object(corpus, "ingest_selected", return_value=[{"state": "quality_review"}]), \
                redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as error:
            corpus.main()
        self.assertNotEqual(error.exception.code, 0)
