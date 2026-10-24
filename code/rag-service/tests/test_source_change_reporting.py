"""Deterministic race controls; real database coverage is opt-in elsewhere."""
import json
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.answer_graph import build_answer_graph
from app.answer_verification import verify_answer
from app.config import settings
from app.evidence_assessment import assess_context
from app.main import app
from app.runtime_client import RuntimeErrorResponse


ITEM = {"document_id": "synthetic", "chunk_id": "chunk", "content": "金额不符须更正。",
        "document_keyword": "synthetic.txt", "metadata": {}}


class ChangingEngine:
    def __init__(self):
        self.current = True

    def retrieve(self, **kwargs):
        return [ITEM]

    def current_evidence(self, items):
        return items if self.current else []


class SourceChangeReportingTests(unittest.TestCase):
    def test_graph_stops_before_assessment_model_and_reports_source_change(self):
        for generate in (True, False):
            with self.subTest(generate_answer=generate):
                engine, runtime = ChangingEngine(), Mock()
                runtime.complete.return_value = '{"intent":"rule","queries":[]}'
                def invalidate(**kwargs):
                    engine.current = False
                    return assess_context(**kwargs)
                with patch("app.answer_graph.assess_context", side_effect=invalidate):
                    result = build_answer_graph(engine, runtime, generate_answer=generate).invoke(
                        {"query": "金额不符怎么办？", "scope": "business_rules", "top_k": 5})["result"]
                self.assertEqual(result["stop_reason"], "source_withdrawn")
                self.assertEqual(result["sources"], [])
                self.assertEqual(result["context_coverage"]["status"], "invalidated_by_source_change")
                self.assertTrue(result["missing"])
                runtime.complete.assert_called_once()  # Planning only; no assessment/draft/retry.
                if generate:
                    self.assertIn("发生变化", result["answer"])
                    self.assertNotIn("模型未完成", result["answer"])
                else:
                    self.assertEqual(result["evidence_status"], "insufficient")

    def test_later_batch_or_joint_check_discards_partial_support_on_source_change(self):
        items = [{**ITEM, "chunk_id": str(index)} for index in range(21)]
        reply = '{"relevant":true,"sufficient":false,"selected":[1],"missing":["旧版本待核对事项"]}'
        for calls_before_failure in (1, 2):
            with self.subTest(calls_before_failure=calls_before_failure):
                complete = Mock(side_effect=[*[reply] * calls_before_failure,
                    RuntimeErrorResponse("synthetic source changed", code="source_changed")])
                result = assess_context(complete=complete, query="金额不符怎么办？", candidates=items, conversation=[])
                self.assertEqual(result.stop_reason, "source_withdrawn")
                self.assertEqual(result.selected, [])
                self.assertFalse(result.assessment.sufficient)
                self.assertFalse(result.coverage["selection_checked"])
                self.assertNotIn("旧版本待核对事项", result.assessment.missing)
                self.assertEqual(complete.call_count, calls_before_failure + 1)

    def test_verification_preserves_source_change_instead_of_model_outage(self):
        report = verify_answer(answer="须更正。[1]", query="金额不符怎么办？", evidence=[ITEM],
            complete=Mock(side_effect=RuntimeErrorResponse("synthetic source changed", code="source_changed")))
        self.assertEqual(report["status"], "source_withdrawn")
        self.assertEqual(report["checks"], [])

    def test_json_and_sse_return_explicit_source_change_without_model_retry(self):
        for path in ("/api/v1/retrievals", "/api/v1/answers", "/api/v1/answers/stream"):
            with self.subTest(path=path):
                engine, runtime = ChangingEngine(), Mock()
                runtime.complete.return_value = '{"intent":"rule","queries":[]}'
                def invalidate(**kwargs):
                    engine.current = False
                    return assess_context(**kwargs)
                with patch.object(settings, "SERVICE_TOKEN", "synthetic-service"), \
                     patch("app.backend_api.postgres_engine", return_value=engine), \
                     patch("app.answer_graph.SDKRuntime", return_value=runtime), \
                     patch("app.answer_graph.assess_context", side_effect=invalidate):
                    client = TestClient(app)  # No lifespan: never initialize shared storage.
                    try:
                        response = client.post(path, headers={"Authorization": "Bearer synthetic-service"},
                                               json={"query": "金额不符怎么办？"})
                    finally:
                        client.close()
                self.assertEqual(response.status_code, 200, response.text)
                if path.endswith("/stream"):
                    result = next(json.loads(part.split("data: ", 1)[1]) for part in response.text.split("\n\n")
                                  if part.startswith("event: result"))
                    self.assertNotIn("event: error", response.text)
                else:
                    result = response.json()
                self.assertEqual(result["stop_reason"], "source_withdrawn")
                self.assertEqual(result["sources"], [])
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("Evidence lifecycle changed", response.text)
                runtime.complete.assert_called_once()
