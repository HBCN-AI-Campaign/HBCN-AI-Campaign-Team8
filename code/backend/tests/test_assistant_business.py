import unittest
import asyncio
import json
import httpx
from unittest.mock import patch

from app.assistant_business import _normalize, run_business_analysis


class BusinessAdapterTests(unittest.TestCase):
    def test_normalize_preserves_parser_ids_and_decimal_strings(self):
        payload = {
            "parse_run_id": "run-x",
            "documents": [{"source_scope": "doc-1", "text": "金额 100.00"}],
            "items": [{"id": "doc-1:amount", "value": "100.00"}, {"id": "doc-2:currency"}],
        }
        result = _normalize("field_resolution", payload, {
            "items": [{"id": "doc-1:amount", "value": "100.00", "verification_status": "verified", "reason": "原文"}],
            "model_trace": [{"model": "deepseek-v4.1-flash"}],
        }, [])
        self.assertEqual([item["id"] for item in result["items"]], ["doc-1:amount", "doc-2:currency"])
        self.assertEqual(result["items"][0]["value"], "100.00")
        self.assertEqual(result["items"][0]["value_origin"], "ai")
        self.assertEqual(result["items"][1]["verification_status"], "needs_review")
        self.assertIn("doc-2:currency", result["error"])

    def test_rule_status_is_restricted_and_missing_items_are_needs_review(self):
        payload = {"task_version": "v1", "items": [{"id": "R-1"}, {"id": "R-2"}]}
        result = _normalize("rule_review", payload, {"items": [{"id": "R-1", "status": "invented"}]}, [])
        self.assertEqual(result["items"][0]["status"], "needs_review")
        self.assertEqual(result["items"][1]["status"], "needs_review")

    def test_invalid_operation_does_not_call_runtime(self):
        with patch("app.assistant_business.run_business_analysis_async") as execute:
            result = run_business_analysis("chat", {"items": []})
        self.assertEqual(result["error"], "unsupported business operation: chat")
        execute.assert_not_called()


class BusinessTransportTests(unittest.TestCase):
    def execute(self, operation, payload, frames):
        requests = []
        async def handler(request):
            requests.append(request)
            if request.url.path == "/readyz":
                return httpx.Response(200, json={"status": "ready", "configured": True, "assistant_protocol": 2, "request_timeout_ms": 120000})
            return httpx.Response(200, text="".join("data: " + json.dumps(frame) + "\n\n" for frame in frames))
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch("app.assistant_business.httpx.AsyncClient", return_value=client), patch("app.assistant_business.settings.ASSISTANT_RUNTIME_URL", "http://runtime"), patch("app.assistant_business.settings.ASSISTANT_RUNTIME_TOKEN", "secret"):
            result = run_business_analysis(operation, payload)
        return result, requests

    def test_full_payload_bypasses_chat_truncation_and_preserves_amount(self):
        documents = [{"source_scope": str(i), "text": "x" * 6000} for i in range(25)]
        payload = {"parse_run_id": "parse-only", "items": [{"id": "DOC:amount", "data_type": "decimal"}], "documents": documents}
        result, requests = self.execute("field_resolution", payload, [
            {"event": "model_trace", "trace": {"tokens": {"input": 12, "output": 3}}},
            {"event": "assistant_result", "structured": {"items": [{"id": "DOC:amount", "value": "123456789123456789.00", "verification_status": "needs_review", "reason": "原文", "confidence": 0.01}], "model_trace": [{"forged": True}]}}])
        self.assertIsNone(result["error"])
        self.assertEqual(result["items"][0]["value"], "123456789123456789.00")
        self.assertEqual(result["model_trace"], [{"tokens": {"input": 12, "output": 3}}])
        sent = json.loads(requests[-1].content)
        self.assertEqual(sent["business_payload"], payload)
        self.assertEqual(sent["mode"], "business")
        self.assertNotIn("task_id", sent["business_payload"])

    def test_invalid_item_does_not_drop_valid_rule_or_reminder(self):
        payload = {"task_id": 6, "task_version": 2, "items": [{"id": "R1"}, {"id": "R2"}]}
        result, _ = self.execute("rule_review", payload, [{"event": "assistant_result", "answer": json.dumps({"items": [
            {"id": "R1", "status": "pass", "reason": "满足", "reminder": "查原件", "confidence": None},
            {"id": "R2", "status": "invented", "reason": "bad"}]})}])
        self.assertEqual(result["items"][0]["status"], "pass")
        self.assertEqual(result["items"][0]["reminder"], "查原件")
        self.assertEqual(result["items"][1]["error"], "invalid_item")

    def test_fenced_json_and_active_event_loop(self):
        async def run():
            result, _ = self.execute("rule_review", {"items": [{"id": "R1"}]}, [{"event": "assistant_result", "answer": '```json\n{"items":[{"id":"R1","status":"fail","reason":"金额不符"}]}\n```'}])
            return result
        self.assertEqual(asyncio.run(run())["items"][0]["status"], "fail")

    def test_truncated_json_is_error_not_success(self):
        result, _ = self.execute("rule_review", {"items": [{"id": "R1"}]}, [{"event": "assistant_result", "answer": '{"items":['}])
        self.assertTrue(result["error"])
        self.assertEqual(result["items"], [])


if __name__ == "__main__":
    unittest.main()
