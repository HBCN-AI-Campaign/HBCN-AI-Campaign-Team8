"""Code-only material grouping regression; all sources are isolated fixtures."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from app.business_review.c1 import C1Client, Question, VERSION, review_batches
from app.business_review.c1_rule_review import _checklist_rules, _source_rule, review_rules


def pair(key, docs=None, subrules=None):
    definition = {"docs": docs or []}
    if subrules is not None:
        definition["sub_rules"] = subrules
    return Question(key, "Synthetic comparison"), {"rule_id": key, "source_definition": definition}


class MaterialBatchTests(unittest.TestCase):
    def test_same_materials_share_a_batch_and_groups_keep_first_appearance_order(self):
        pending = [pair("date", ["DD", "FOL"]), pair("pay", ["DD", "PAY"]),
            pair("currency", ["FOL", "DD", "DD"]), pair("amount", ["DD", "PAY"])]
        batches = list(review_batches({"task_id": 1}, pending))
        self.assertEqual([[q.id for q, _ in b] for b, _ in batches],
                         [["date", "currency"], ["pay", "amount"]])
        self.assertEqual([[i["id"] for i in p["items"]] for _, p in batches],
                         [["date", "currency"], ["pay", "amount"]])

    def test_active_subrule_materials_define_association_with_parent_fallback(self):
        pending = [pair("a", ["OTHER"], [{"docs": ["DD", "FOL"]}]),
            pair("b", ["FOL", "DD"]), pair("c", ["DD", "FOL"], [{"seq": 1}]),
            pair("d", ["OTHER"], [{"docs": ["DD"]}, {"docs": ["PAY"]}])]
        self.assertEqual([[q.id for q, _ in b] for b, _ in review_batches({}, pending)],
                         [["a", "b", "c"], ["d"]])

    def test_undeclared_rules_still_execute_in_a_whole_case_batch(self):
        pending = [(Question("unknown", "full case"), None), pair("known", ["DD"]), pair("other")]
        self.assertEqual([[q.id for q, _ in b] for b, _ in review_batches({}, pending)],
                         [["unknown", "other"], ["known"]])

    def test_large_sources_keep_full_context_and_only_one_question_limit(self):
        source = {"page": 4, "text": "synthetic source " * 80_000, "bbox": None}
        base = {"task_version": "fixture", "documents": [
            {"doc_code": "DD", "type_code": "DD", "fields": {"amount": "100"}, "sources": {"amount": source}},
            {"doc_code": "OTHER", "type_code": "OTHER", "fields": {"purpose": "Cross-document context"}}]}
        original = copy.deepcopy(base)
        pending = [pair(str(i), ["DD", "FOL"]) for i in range(60)]
        batches = list(review_batches(base, pending))
        self.assertEqual(len(batches), 5)
        self.assertEqual([len(payload['items']) for _, payload in batches], [12] * 5)
        self.assertIs(batches[0][1]["documents"], base["documents"])
        self.assertEqual(base, original)

    def test_glm_uses_the_same_association_and_all_authorized_documents(self):
        base = {"documents": [{"doc_code": "ALL-AUTHORIZED"}]}
        pending = [pair("a", ["DD", "FOL"]), pair("b", ["FOL", "DD"]), pair("c", ["PAY"])]
        batches = list(review_batches(base, pending, "glm_escalation"))
        self.assertEqual([len(b) for b, _ in batches], [2, 1])
        for _, payload in batches:
            self.assertEqual(payload["documents"], base["documents"])
            self.assertTrue(all(i["route"] == "glm_escalation" for i in payload["items"]))

    def test_all_86_source_details_are_preserved_exactly_once(self):
        pending = []
        for rule in _checklist_rules().values():
            for sub in rule["sub_rules"]:
                key = str(rule["id"]) + "__" + str(sub["seq"])
                pending.append((Question(key, "fixture"), {"rule_id": key,
                    "source_definition": {**rule, "sub_rules": [sub]}}))
        batches = list(review_batches({}, pending))
        expected = [q.id for q, _ in pending]
        actual = [q.id for batch, _ in batches for q, _ in batch]
        self.assertEqual(len(expected), 86)
        self.assertCountEqual(actual, expected)
        self.assertEqual(len(actual), len(set(actual)))
        self.assertLess(len(batches), len(pending))

    def test_numbered_facility_currency_and_amount_share_declared_materials(self):
        ids = ["R06S01", "R07S01", "R08S01"]
        pending = [(Question(key, "fixture"), {"rule_id": key,
            "source_definition": _source_rule(key)["source_definition"]}) for key in ids]
        result = list(review_batches({}, pending))
        self.assertEqual(len(result), 1)
        self.assertEqual([item["id"] for item in result[0][1]["items"]], ids)

    def test_empty_input_does_not_create_requests(self):
        self.assertEqual(list(review_batches({}, [])), [])

    def test_current_results_are_reused_and_only_failed_items_are_resubmitted(self):
        ids = ["R06S01", "R07S01", "R08S01"]
        findings = [{"finding_id": key, "rule_id": key, "status": "needs_review"} for key in ids]
        previous = [{**finding, "c1": {"version": VERSION}, "c1_review": {
            "status": "needs_review", "reason": "Saved first review",
            **({"service_error": "sdk_failed"} if index == 1 else {})}}
            for index, finding in enumerate(findings)]
        original = copy.deepcopy(previous)
        task = SimpleNamespace(id=1, documents=[])
        def execute(state, questions, client):
            self.assertEqual([q.id for q in questions], [ids[1]])
            return {"items": {ids[1]: {"status": "needs_review", "reason": "Retried review"}}}
        with patch("app.business_review.service.input_fingerprint", return_value="same-input"), \
                patch("app.business_review.c1_rule_review.decide", side_effect=execute) as sdk:
            result = review_rules(task, findings, C1Client(), previous_findings=previous)
        sdk.assert_called_once()
        self.assertEqual(result["reused_rule_ids"], [ids[0], ids[2]])
        self.assertCountEqual(result["items"], ids)
        self.assertEqual(result["items"][ids[0]]["reason"], "Saved first review")
        self.assertEqual(result["items"][ids[1]]["reason"], "Retried review")
        self.assertEqual(previous, original)

    def test_old_review_version_is_not_reused_after_route_changes(self):
        finding = {"finding_id": "R06S01", "rule_id": "R06S01", "status": "needs_review"}
        previous = [{**finding, "c1": {"version": "retired-route"},
                     "c1_review": {"status": "pass", "reason": "Old route"}}]
        with patch("app.business_review.service.input_fingerprint", return_value="same-input"), \
                patch("app.business_review.c1_rule_review.decide", return_value={"items": {
                    "R06S01": {"status": "needs_review", "reason": "Current route"}}}) as sdk:
            result = review_rules(SimpleNamespace(id=1, documents=[]), [finding], C1Client(),
                                  previous_findings=previous)
        sdk.assert_called_once()
        self.assertEqual(result["reused_rule_ids"], [])
        self.assertEqual(finding["status"], "needs_review")
