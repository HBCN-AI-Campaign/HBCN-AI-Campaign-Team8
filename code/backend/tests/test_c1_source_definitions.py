import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.business_review.c1_rule_review import _checklist_rules, review_rules


class C1SourceDefinitionTests(unittest.TestCase):
    def test_source_catalog_contains_all_groups_and_subrules(self):
        source = Path(__file__).resolve().parents[3] / "database" / "material" / "checklist_rules.json"
        catalog = _checklist_rules()
        self.assertEqual(len(catalog), 33)
        self.assertEqual(sum(len(rule.get("sub_rules", [])) for rule in catalog.values()), 86)
        self.assertEqual(source.name, "checklist_rules.json")

    def test_business_states_receive_full_source_rule_or_explicit_unmapped_reason(self):
        findings = [
            {"rule_id": "DRAWDOWN__DATE", "rule_name": "日期", "status": "pass", "raw_status": "pass"},
            {"rule_id": "SUPPORTING__PURPOSE_COVERAGE", "rule_name": "用途覆盖", "status": "fail", "raw_status": "fail"},
            {"rule_id": "PARSING_READY", "rule_name": "旧解析门禁", "status": "needs_review", "raw_status": "warn"},
            {"rule_id": "COMPLIANCE__REGULATION", "rule_name": "法规", "status": "not_applicable", "raw_status": "skip"},
            {"rule_id": "OCR_PARSE_QUALITY_REVIEW", "tier": "parse_quality", "rule_name": "OCR质量",
             "status": "needs_review", "raw_status": "warn"},
        ]
        task = SimpleNamespace(id=7, task_code="SYNTHETIC", borrower="fixture", drawdown_currency="CNY",
                               drawdown_amount="1", documents=[])
        captured = []

        def decide(state, questions, client, **kwargs):
            payload = json.loads(state)
            captured.extend((payload["rules"], questions))
            return {"items": {rule["rule_id"]: {"status": "needs_review", "route": "llm_middle", "trace": []}
                              for rule in payload["rules"]}}

        with patch("app.business_review.c1_rule_review.decide", side_effect=decide):
            result = review_rules(task, findings, None)

        submitted = captured[0]
        submitted_ids = {rule["rule_id"] for rule in submitted}
        self.assertEqual(submitted_ids, {"DRAWDOWN__DATE", "SUPPORTING__PURPOSE_COVERAGE",
                                         "PARSING_READY", "COMPLIANCE__REGULATION"})
        by_id = {rule["rule_id"]: rule for rule in submitted}
        date_rule = by_id["DRAWDOWN__DATE"]
        self.assertEqual(date_rule["source_mapping"]["status"], "mapped")
        self.assertEqual(len(date_rule["source_definition"]["sub_rules"]), 3)
        self.assertTrue(all({"logic", "note", "must_do"} <= sub.keys()
                            for sub in date_rule["source_definition"]["sub_rules"]))
        purpose = by_id["SUPPORTING__PURPOSE_COVERAGE"]
        self.assertEqual(purpose["source_mapping"]["status"], "unmapped")
        self.assertTrue(purpose["source_mapping"]["reason"])
        unmapped = by_id["COMPLIANCE__REGULATION"]
        self.assertEqual(unmapped["source_mapping"]["status"], "unmapped")
        self.assertIn("无同义来源组", unmapped["source_mapping"]["reason"])
        questions = captured[1]
        self.assertIn('"must_do"', next(q.proposition for q in questions if q.id == "DRAWDOWN__DATE"))
        self.assertIn("旧解析门禁", next(q.proposition for q in questions if q.id == "PARSING_READY"))
        self.assertNotIn("OCR_PARSE_QUALITY_REVIEW", result["items"])
        self.assertEqual(set(result["items"]), submitted_ids)

    def test_goods_finding_subrules_follow_mapping_rows_without_cross_assignment(self):
        from app.business_review.c1_rule_review import _finding_source_rows, _source_rule, _mapping_reference
        mapping = _finding_source_rows()
        for rid in sorted({row["website_finding_id"] for row in mapping if row.get("website_finding_id")}):
            rows = [row for row in mapping if row.get("website_finding_id") == rid]
            source = _source_rule(rid)
            self.assertEqual(source["mapping_rows"], [_mapping_reference(row) for row in rows], rid)
            expected = {row["subrule_id"] for row in rows}
            actual = {f"{source['business_group_id']}__{sub['seq']}"
                      for sub in source["source_definition"]["sub_rules"]}
            self.assertEqual(actual, expected, rid)
        for rid in ("SUPPORTING__GOODS_OR_SERVICE", "SUPPORTING__PURPOSE_COVERAGE", "SUPPORTING__GOODS_FOL_PURPOSE"):
            rows = [row for row in mapping if row.get("website_finding_id") == rid]
            source = _source_rule(rid)
            self.assertEqual(source["mapping_rows"], [_mapping_reference(row) for row in rows])
            if rows:
                self.assertEqual(source["source_definition"]["id"], rows[0]["business_group_id"])
                expected = {row["subrule_id"] for row in rows}
                actual = {f"{source['business_group_id']}__{sub['seq']}"
                          for sub in source["source_definition"]["sub_rules"]}
                self.assertEqual(actual, expected)
            else:
                self.assertIsNone(source.get("source_definition"))
        goods = _source_rule("SUPPORTING__GOODS_OR_SERVICE")
        self.assertEqual({sub["seq"] for sub in goods["source_definition"]["sub_rules"]}, set(range(1, 10)))
        self.assertIn("SUPPORTING__GOODS_OR_SERVICE__5",
                      {row["subrule_id"] for row in goods["mapping_rows"]})
        self.assertIn("SUPPORTING__GOODS_OR_SERVICE__8",
                      {row["subrule_id"] for row in goods["mapping_rows"]})
        rows_57_60 = {row["source_row"]: row for row in goods["mapping_rows"] if row["source_row"] in {57, 60}}
        self.assertEqual(rows_57_60[57]["website_finding_id"], "SUPPORTING__GOODS_OR_SERVICE")
        self.assertEqual(rows_57_60[60]["website_finding_id"], "SUPPORTING__GOODS_OR_SERVICE")
        self.assertEqual(rows_57_60[60]["source_logic"],
                         "check goods_or_service matches FACILITY_LETTER.purpose and loan_eligible(goods_or_service)")


if __name__ == "__main__":
    unittest.main()
