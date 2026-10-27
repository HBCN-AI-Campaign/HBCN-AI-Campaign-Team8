import json
import unittest
from unittest.mock import patch

import httpx

from app.config import settings
from app.runtime_client import SDKRuntime, RuntimeErrorResponse, structured_result
from app.runtime_schemas import MACHINE_PROTOCOL, STAGES, schema_entry, schema_manifest


class StructuredRuntimeTests(unittest.TestCase):
    def setUp(self):
        for p in (patch.object(settings, "RAG_RUNTIME_MODE", "structured"),
                  patch.object(settings, "ASSISTANT_RUNTIME_URL", "http://runtime.test"),
                  patch("app.runtime_client.runtime_token", return_value="synthetic-token")):
            p.start()
            self.addCleanup(p.stop)

    def terminal(self, stage="assessment", result=None):
        return {"event": "rag_result", "machine_protocol": 1, "stage": stage,
                "schema_sha256": schema_entry(stage)["sha256"], "model_requests": 1,
                "result": result or {"relevant": True, "sufficient": False, "selected": [1], "missing": ["合成缺口"]}}

    def call(self, events, **kwargs):
        self.requests = []
        def handler(request):
            self.requests.append(request)
            return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch("app.runtime_client.httpx.AsyncClient", return_value=client):
            return SDKRuntime().complete(message="合成测试", instructions="合成规则", evidence=[], stage="assessment", **kwargs)

    def test_machine_endpoint_has_explicit_schema_and_no_text_fallback(self):
        answer = self.call([{"event": "rag_step"}, self.terminal()])
        self.assertEqual(json.loads(answer)["selected"], [1])
        self.assertEqual(len(self.requests), 1)
        request = self.requests[0]
        self.assertEqual(request.url.path, "/rag/runs")
        body = json.loads(request.content)
        self.assertEqual(body["assistant_protocol"], 2)
        self.assertEqual(body["machine_protocol"], MACHINE_PROTOCOL)
        self.assertEqual(body["schema_sha256"], schema_entry("assessment")["sha256"])
        with self.assertRaises(RuntimeErrorResponse) as caught:
            self.call([{"event": "assistant_result", "answer": json.dumps(self.terminal()["result"])}])
        self.assertEqual(caught.exception.code, "structured_unsupported")

    def test_terminal_mismatch_wrong_types_and_extra_fields_are_rejected(self):
        good = self.terminal()
        for change in ({"stage": "plan"}, {"schema_sha256": "wrong"}, {"model_requests": True},
                       {"model_requests": 2}, {"machine_protocol": True}, {"result": "ordinary prose"},
                       {"result": {**good["result"], "sufficient": "false"}},
                       {"result": {**good["result"], "selected": [True]}},
                       {"result": {**good["result"], "unexpected": "do not discard"}}):
            with self.subTest(change=change), self.assertRaises(RuntimeErrorResponse) as caught:
                self.call([{**good, **change}])
            self.assertEqual(caught.exception.code, "invalid_structured_result")

    def test_all_four_schemas_validate_but_business_checks_remain_separate(self):
        results = {
            "plan": {"intent": "rule"},
            "assessment": {"relevant": True, "sufficient": True, "selected": [999]},
            "draft": {"statements": [{"text": "合成结论", "supports": [{"citation": 1, "quote": "合成原文"}]}]},
            "verification": {"checks": [{"segment": 1, "verdict": "supported", "reason": "合成理由", "supports": []}]},
        }
        for stage, result in results.items():
            terminal = self.terminal(stage, result)
            self.assertEqual(json.loads(structured_result(terminal, terminal)), result)
        # 999 is schema-valid but must still fail the evidence batch's index check.
        from app.evidence_assessment import _parse
        with self.assertRaises(ValueError):
            _parse(json.dumps(results["assessment"]), [{"content": "合成原文"}])

    def test_readiness_requires_exact_stage_schema_manifest_without_model_calls(self):
        good = {"status": "ready", "configured": True, "assistant_protocol": 2, "machine_protocol": 1,
                "stage_schemas": {s: schema_entry(s)["sha256"] for s in STAGES}}
        for change, expected in (({}, True), ({"machine_protocol": True}, False), ({"stage_schemas": {}}, False), ({"machine_protocol": 2}, False)):
            with self.subTest(change=change), patch("app.runtime_client.httpx.get", return_value=httpx.Response(200, json={**good, **change})):
                self.assertEqual(SDKRuntime().health(), expected)
        with patch.object(settings, "RAG_RUNTIME_MODE", "text"), patch("app.runtime_client.httpx.get", return_value=httpx.Response(200, json=good)):
            self.assertFalse(SDKRuntime().health())

    def test_machine_error_is_safe_and_unknown_endpoint_is_not_retried(self):
        with self.assertRaises(RuntimeErrorResponse) as caught:
            self.call([{"event": "rag_error", "code": "runtime_timeout", "detail": "SYNTHETIC-SECRET"}])
        self.assertEqual(caught.exception.code, "runtime_timeout")
        self.assertNotIn("SYNTHETIC-SECRET", str(caught.exception))
        for status in (404, 422, 501):
            client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(status)))
            with patch("app.runtime_client.httpx.AsyncClient", return_value=client), self.assertRaises(RuntimeErrorResponse) as caught:
                SDKRuntime().complete(message="合成", instructions="", evidence=[], stage="plan")
            self.assertEqual(caught.exception.code, "structured_unsupported")

    def test_unknown_stage_rejected_before_transport_and_bundled_schema_matches(self):
        with patch("app.runtime_client.httpx.AsyncClient") as client, self.assertRaises(RuntimeErrorResponse):
            SDKRuntime().complete(message="合成", instructions="", evidence=[], stage="untrusted_stage")
        client.assert_not_called()
        from pathlib import Path
        path = Path(__file__).resolve().parents[1] / "machine-runtime/schemas.json"
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), schema_manifest())
