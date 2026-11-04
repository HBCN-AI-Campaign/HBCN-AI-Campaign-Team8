"""Synthetic SDK cascade regression. No model or network access is needed."""
import json
import unittest
from unittest.mock import patch

from app.business_review.c1 import C1Client, Question, ReviewInputMismatch, decide


class C1Tests(unittest.TestCase):
    def context(self, ids=("a", "b", "c")):
        return {"task_id": 7, "task_version": "fixture-v1", "documents": [
            {"doc_code": "DD-1", "type_code": "DRAWDOWN_INSTRUCTION", "fields": {"amount": "100"},
             "sources": {"amount": {"page": 1, "block_id": "ocr-amount-1",
                                      "method": "textin_sdk", "text": "Amount 100"}}},
            {"doc_code": "FOL-1", "type_code": "FACILITY_LETTER", "fields": {"amount": "100"}},
            {"doc_code": "PAY-1", "type_code": "PAYMENT_INSTRUCTION", "fields": {"amount": "100"}}],
            "rules": [{"rule_id": key, "source_definition": {
                "docs": ["DRAWDOWN_INSTRUCTION", "FACILITY_LETTER"]}} for key in ids]}

    def item(self, key, status="needs_review", **extra):
        return {"id": key, "status": status, "reason": "Synthetic comparison result",
            "evidence_refs": [{"doc_code": "DD-1", "page": 1, "text": "Amount 100"}], **extra}

    def review(self, response, ids=("a", "b", "c")):
        client = C1Client()
        with patch("app.business_review.c1.run_business_analysis", **response) as sdk:
            result = decide(json.dumps(self.context(ids)), [Question(key, "Compare facts") for key in ids], client)
        return result["items"], sdk, client

    def test_all_four_states_use_one_deepseek_call_without_probability_routing(self):
        ids = ("a", "b", "c", "d")
        states = ("pass", "fail", "needs_review", "not_applicable")
        rows, sdk, client = self.review({"return_value": {"items": [
            self.item(key, status, confidence=.01) for key, status in zip(ids, states)]}}, ids)
        self.assertEqual([rows[key]["status"] for key in ids], list(states))
        sdk.assert_called_once()
        self.assertEqual(sdk.call_args.kwargs, {"model": "deepseek-v4.1-flash"})
        self.assertEqual(len(client.calls), 1)
        self.assertTrue(all(row["route"] == "deepseek" for row in rows.values()))
        self.assertTrue(all("p_jev" not in row for row in rows.values()))

    def test_missing_materials_do_not_upgrade(self):
        rows, sdk, _ = self.review({"return_value": {"items": [
            self.item(key, review_issue="missing_evidence") for key in ("a", "b", "c")]}})
        sdk.assert_called_once()
        self.assertEqual(rows["a"]["status"], "needs_review")
        self.assertNotIn("service_error", rows["a"])

    def test_only_explicit_unresolved_complex_items_upgrade_together_once(self):
        def respond(operation, payload, *, model):
            self.assertEqual(operation, "rule_review")
            if model == "deepseek-v4.1-flash":
                return {"items": [self.item("a", "pass"),
                    self.item("b", review_issue="complex_reasoning"),
                    self.item("c", review_issue="complex_reasoning")]}
            self.assertEqual(model, "glm-5.3")
            self.assertEqual([item["id"] for item in payload["items"]], ["b", "c"])
            self.assertEqual([item["id"] for item in payload["first_review"]], ["b", "c"])
            self.assertEqual(len(payload["documents"]), 3)
            return {"items": [self.item("b", "fail"), self.item("c", review_issue="complex_reasoning")]}
        rows, sdk, _ = self.review({"side_effect": respond})
        self.assertEqual(sdk.call_count, 2)
        self.assertEqual([rows[k]["status"] for k in ("a", "b", "c")], ["pass", "fail", "needs_review"])
        self.assertEqual(rows["b"]["route"], "glm_escalation")
        self.assertEqual(rows["b"]["model"], "glm-5.3")
        self.assertTrue(any(t.get("operation") == "model_escalation" for t in rows["b"]["trace"]))

    def test_technical_failure_and_resolved_items_do_not_upgrade(self):
        rows, sdk, _ = self.review({"return_value": {"items": [
            self.item("a", "pass", review_issue="complex_reasoning"),
            self.item("b", review_issue="complex_reasoning", error="invalid_item")]}})
        sdk.assert_called_once()
        self.assertEqual(rows["a"]["status"], "pass")
        self.assertIn("service_error", rows["b"])
        self.assertIn("service_error", rows["c"])

    def test_glm_failure_preserves_first_result_and_independent_conclusion(self):
        first = {"items": [self.item("a", "pass"), self.item("b", reason="Specific semantic doubt",
            review_issue="complex_reasoning"), self.item("c", review_issue="missing_evidence")]}
        rows, sdk, _ = self.review({"side_effect": [first, RuntimeError("synthetic transport failure")]})
        self.assertEqual(sdk.call_count, 2)
        self.assertEqual(rows["a"]["status"], "pass")
        self.assertEqual(rows["b"]["reason"], "Specific semantic doubt")
        self.assertEqual(rows["b"]["service_error"], "glm_review_failed")
        self.assertEqual(rows["b"]["evidence_refs"][0]['text'], first["items"][1]["evidence_refs"][0]['text'])
        self.assertNotIn("service_error", rows["c"])

    def test_glm_identity_mismatch_preserves_first_result(self):
        first = {"items": [self.item("a", "pass"),
            self.item("b", review_issue="complex_reasoning"), self.item("c")]}
        rows, _, _ = self.review({"side_effect": [first,
            {"task_id": 999, "items": [self.item("b", "pass")]}]})
        self.assertEqual(rows["a"]["status"], "pass")
        self.assertEqual(rows["b"]["reason"], first["items"][1]["reason"])
        self.assertEqual(rows["b"]["service_error"], "glm_review_failed")

    def test_glm_partial_failure_does_not_erase_successful_sibling(self):
        first = {"items": [self.item("a", "pass"), self.item("b", review_issue="complex_reasoning"),
            self.item("c", review_issue="complex_reasoning")]}
        rows, _, _ = self.review({"side_effect": [first, {"items": [self.item("b", "pass")]}]})
        self.assertEqual(rows["b"]["status"], "pass")
        self.assertEqual(rows["c"]["service_error"], "glm_review_failed")
        self.assertEqual(rows["a"]["status"], "pass")

    def test_duplicate_and_invalid_items_are_isolated(self):
        rows, sdk, _ = self.review({"return_value": {"items": [
            self.item("a", "pass"), self.item("b"), self.item("b"), {"id": "c", "status": "pass"}]}})
        sdk.assert_called_once()
        self.assertEqual(rows["a"]["status"], "pass")
        self.assertTrue(all(rows[k].get("service_error") for k in ("b", "c")))

    def test_unsupported_quote_is_unverified_without_rewriting_model_status(self):
        rows, sdk, _ = self.review({"return_value": {"items": [self.item("a", "pass",
            evidence_refs=[{"doc_code": "DD-1", "page": 1, "text": "Invented quotation"}])]}}, ("a",))
        self.assertEqual(rows["a"]["status"], "pass")
        self.assertEqual(rows["a"]["evidence_refs"][0]['text'], 'Invented quotation')
        self.assertEqual(rows["a"]["evidence_refs"][0]['verification_status'], 'unverified')
        self.assertNotIn('page', rows['a']['evidence_refs'][0])
        sdk.assert_called_once()

    def test_primary_identity_mismatch_is_rejected(self):
        with self.assertRaises(ReviewInputMismatch):
            self.review({"return_value": {"task_version": "stale", "items": [self.item("a", "pass")]}}, ("a",))

    def test_duplicate_question_ids_are_rejected_before_sdk(self):
        with patch("app.business_review.c1.run_business_analysis") as sdk:
            with self.assertRaises(ValueError):
                decide("{}", [Question("a", "first"), Question("a", "duplicate")], C1Client())
        sdk.assert_not_called()
