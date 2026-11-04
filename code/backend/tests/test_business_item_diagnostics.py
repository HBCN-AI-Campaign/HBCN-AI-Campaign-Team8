"""Offline diagnosis of the real review's indistinguishable invalid-item errors."""
import json
import unittest
from unittest.mock import patch

import httpx

from app.assistant_business import _normalize, run_business_analysis
from app.business_review.c1 import C1Client, Question, decide


class BusinessItemDiagnosticsTests(unittest.TestCase):
    def test_length_step_does_not_discard_a_complete_structured_receipt(self):
        payload = {"items": [{"id": "R1"}, {"id": "R2"}]}
        receipt = {"items": [{"id": key, "status": "needs_review", "reason": "合成依据缺口"}
                             for key in ("R1", "R2")]}

        def execute(structured):
            async def handler(request):
                if request.url.path == "/readyz":
                    return httpx.Response(200, json={"status": "ready", "configured": True,
                        "assistant_protocol": 2, "request_timeout_ms": 120000})
                events = [
                    {"event": "model_trace", "trace": {"finish_reason": "length",
                        "tokens": {"input": 65823, "output": 1609, "reasoning": 30391}}},
                    {"event": "assistant_result", "answer": None, "structured": structured},
                ]
                return httpx.Response(200, text="".join("data: " + json.dumps(event) + "\n\n"
                                                       for event in events))
            client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
            with patch("app.assistant_business.httpx.AsyncClient", return_value=client), \
                    patch("app.assistant_business.settings.ASSISTANT_RUNTIME_URL", "http://offline"), \
                    patch("app.assistant_business.settings.ASSISTANT_RUNTIME_TOKEN", "synthetic"):
                return run_business_analysis("rule_review", payload)

        complete = execute(receipt)
        self.assertIsNone(complete["error"])
        self.assertEqual(len(complete["items"]), 2)
        self.assertEqual(complete["model_trace"][0]["finish_reason"], "length")

        partial = execute({"items": receipt["items"][:1]})
        self.assertNotIn("error", partial["items"][0])
        self.assertEqual(partial["items"][1]["error"], "invalid_item")
        self.assertEqual(partial["model_trace"][-1]["type"], "missing_item")
        # An earlier length event alone does not invalidate a later valid receipt.
        self.assertIsNone(execute(receipt)["error"])

    def test_failure_types_are_distinct_without_losing_valid_items(self):
        valid = {"id": "GOOD", "status": "needs_review", "reason": "合成材料待补充",
                 "reminder": "补充合成材料"}
        payload = {"items": [{"id": "GOOD"}, {"id": "BAD"}]}
        cases = [
            ([], "missing_item"),
            ([{**valid, "id": "BAD"}] * 2, "duplicate_item"),
            ([{**valid, "id": "BAD", "error": "PRIVATE_UPSTREAM_DETAIL"}], "upstream_item_error"),
            ([{**valid, "id": "BAD", "status": "PRIVATE_INVALID_STATUS"}], "schema_validation"),
        ]
        for items, expected in cases:
            with self.subTest(expected=expected):
                original_trace = [{"finish_reason": "length", "tokens": {"reasoning": 30391, "output": 1609}}]
                result = _normalize("rule_review", payload, {"items": [valid, *items]}, original_trace)
                self.assertEqual(result["items"][0]["reason"], valid["reason"])
                self.assertEqual(result["items"][0]["reminder"], valid["reminder"])
                self.assertEqual(result["items"][1]["error"], "invalid_item")
                self.assertEqual(result["error"], "invalid_items:BAD")
                diagnostics = [row for row in result["model_trace"]
                               if row.get("runtime_event") == "structured_item_invalid"]
                self.assertEqual(len(diagnostics), 1)
                self.assertEqual(diagnostics[0]["item_id"], "BAD")
                self.assertEqual(diagnostics[0]["type"], expected)
                self.assertNotIn("PRIVATE_", json.dumps(diagnostics))
                self.assertEqual(len(original_trace), 1)
                self.assertEqual(result["model_trace"][0], original_trace[0])

    def test_schema_diagnosis_keeps_only_field_and_error_type(self):
        payload = {"items": [{"id": "R1"}]}
        returned = {"id": "R1", "status": "needs_review", "reason": {"PRIVATE_KEY": "PRIVATE_BODY"},
                    "reminder": [{"PRIVATE_REMINDER": "PRIVATE_VALUE"}], "confidence": 2}
        result = _normalize("rule_review", payload, {"items": [returned]}, [])
        self.assertTrue(result["model_trace"], "invalid items must retain a safe diagnosis")
        diagnostic = result["model_trace"][0]
        self.assertEqual(diagnostic["type"], "schema_validation")
        errors = {(row["field"], row["type"]) for row in diagnostic["fields"]}
        self.assertIn(("reason", "string_type"), errors)
        self.assertIn(("confidence", "less_than_equal"), errors)
        self.assertTrue(any(field == "reminder" for field, _ in errors))
        self.assertNotIn("PRIVATE_", json.dumps(diagnostic))
        self.assertEqual(result["items"][0]["status"], "needs_review")

    def test_field_contract_diagnosis_and_c1_trace_survive(self):
        payload = {"items": [{"id": "DOC:amount", "value": "99.00", "value_origin": "code"}]}
        candidate = {"id": "DOC:amount", "value": "100.00", "verification_status": "verified",
                     "reason": "合成原文", "evidence_refs": [{"doc_code": "PRIVATE_OTHER_DOC", "text": "PRIVATE_SOURCE"}]}
        result = _normalize("field_resolution", payload, {"items": [candidate]}, [])
        self.assertTrue(result["model_trace"], "field contract failures must retain a safe diagnosis")
        self.assertEqual(result["model_trace"][0]["type"], "wrong_document_reference")
        self.assertEqual(result["items"][0]["value"], "99.00")
        self.assertEqual(result["items"][0]["value_origin"], "code")
        self.assertNotIn("PRIVATE_", json.dumps(result["model_trace"]))

        result = _normalize("rule_review", {"items": [{"id": "R1"}]}, {"items": []}, [])
        with patch("app.business_review.c1.run_business_analysis", return_value=result):
            client = C1Client()
            output = decide("{}", [Question("R1", "合成规则")], client)
        self.assertEqual(output["items"]["R1"]["service_error"], "invalid_sdk_item")
        self.assertEqual(output["items"]["R1"]["trace"], result["model_trace"])
        self.assertEqual(client.calls[0]["model_trace"], result["model_trace"])


if __name__ == "__main__":
    unittest.main()
