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
            captured.append({"rules": payload["rules"], "questions": questions})
            return {"items": {rule["rule_id"]: {"status": "needs_review", "route": "llm_middle", "trace": []}
                              for rule in payload["rules"]}}

        with patch("app.business_review.c1_rule_review.decide", side_effect=decide):
            result = review_rules(task, findings, None)

        submitted = [rule for batch in captured for rule in batch["rules"]]
        submitted_ids = {rule["rule_id"] for rule in submitted}
        self.assertEqual(submitted_ids, {"DRAWDOWN__DATE", "SUPPORTING__PURPOSE_COVERAGE",
                                         "COMPLIANCE__REGULATION"})
        self.assertNotIn("PARSING_READY", submitted_ids)
        by_id = {rule["rule_id"]: rule for rule in submitted}
        date_rule = by_id["DRAWDOWN__DATE"]
        self.assertEqual(date_rule["source_mapping"]["status"], "mapped")
        self.assertEqual(len(date_rule["source_definition"]["sub_rules"]), 3)
        self.assertTrue(all({"logic", "note", "must_do"} <= sub.keys()
                            for sub in date_rule["source_definition"]["sub_rules"]))
        purpose = by_id["SUPPORTING__PURPOSE_COVERAGE"]
        self.assertEqual(purpose["source_mapping"]["status"], "mapped")
        self.assertEqual(purpose["source_mapping"]["mapping_kind"], "explicit_business_finding_alias")
        self.assertEqual(purpose["source_definition"]["sub_rules"][0]["seq"], 5)
        unmapped = by_id["COMPLIANCE__REGULATION"]
        self.assertEqual(unmapped["source_mapping"]["status"], "unmapped")
        self.assertIn("无同义来源组", unmapped["source_mapping"]["reason"])
        questions = [question for batch in captured for question in batch["questions"]]
        self.assertIn('"must_do"', next(q.proposition for q in questions if q.id == "DRAWDOWN__DATE"))
        self.assertIn("不以缺服务合同否定货款覆盖",
                      next(q.proposition for q in questions
                           if q.id == "SUPPORTING__PURPOSE_COVERAGE"))
        self.assertFalse(any("旧解析门禁" in question.proposition for question in questions))
        self.assertNotIn("PARSING_READY", result["items"])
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
            if rid == "SUPPORTING__GOODS_OR_SERVICE":
                self.assertEqual(source["mapping_rows"], [_mapping_reference(row) for row in rows])
                self.assertEqual(source["source_definition"]["id"], rows[0]["business_group_id"])
                expected = {row["subrule_id"] for row in rows}
                actual = {f"{source['business_group_id']}__{sub['seq']}"
                          for sub in source["source_definition"]["sub_rules"]}
                self.assertEqual(actual, expected)
            else:
                self.assertEqual(source["status"], "mapped")
                self.assertEqual(source["mapping_kind"], "explicit_business_finding_alias")
                self.assertEqual(len(source["mapping_rows"]), 1)
                self.assertEqual(source["mapping_rows"][0]["alias_finding_id"], rid)
                self.assertEqual(source["source_definition"]["id"], rid)
                self.assertEqual(source["source_definition"]["source_business_group_id"],
                                 "SUPPORTING__GOODS_OR_SERVICE")
                self.assertEqual(len(source["source_definition"]["sub_rules"]), 1)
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

    def test_split_aliases_keep_original_goods_mapping_and_distinct_conditions(self):
        from app.business_review.c1_rule_review import _source_rule
        goods = _source_rule("SUPPORTING__GOODS_OR_SERVICE")
        e57 = _source_rule("SUPPORTING__PURPOSE_COVERAGE")
        e60 = _source_rule("SUPPORTING__GOODS_FOL_PURPOSE")
        self.assertEqual({sub["seq"] for sub in goods["source_definition"]["sub_rules"]}, set(range(1, 10)))
        self.assertEqual([sub["seq"] for sub in e57["source_definition"]["sub_rules"]], [5])
        self.assertEqual([sub["seq"] for sub in e60["source_definition"]["sub_rules"]], [8])
        self.assertEqual(e57["mapping_rows"][0]["source_row"], 57)
        self.assertEqual(e60["mapping_rows"][0]["source_row"], 60)
        self.assertEqual(e57["mapping_rows"][0]["website_finding_id"], "SUPPORTING__GOODS_OR_SERVICE")
        self.assertEqual(e60["mapping_rows"][0]["website_finding_id"], "SUPPORTING__GOODS_OR_SERVICE")

    def test_c1_payload_contains_each_alias_source_and_condition(self):
        findings = [
            {"rule_id": "SUPPORTING__PURPOSE_COVERAGE", "rule_name": "用途覆盖",
             "status": "warn", "raw_status": "warn", "why": "用途与商品需独立核对",
             "suggestion": "按第57行判断"},
            {"rule_id": "SUPPORTING__GOODS_FOL_PURPOSE", "rule_name": "FOL商品用途",
             "status": "warn", "raw_status": "warn", "why": "商品与适用FOL用途需核对",
             "suggestion": "按第60行判断"},
        ]
        task = SimpleNamespace(id=8, task_code="SYNTHETIC", borrower="fixture",
                               drawdown_currency="CNY", drawdown_amount="1", documents=[])
        captured = {}

        def decide(state, questions, client, **kwargs):
            captured["payload"] = json.loads(state)
            captured["questions"] = {question.id: question.proposition for question in questions}
            return {"items": {rule["rule_id"]: {"status": "needs_review", "trace": []}
                               for rule in captured["payload"]["rules"]}}

        with patch("app.business_review.c1_rule_review.decide", side_effect=decide):
            result = __import__("app.business_review.c1_rule_review", fromlist=["review_rules"]).review_rules(
                task, findings, None)
        rules = {rule["rule_id"]: rule for rule in captured["payload"]["rules"]}
        self.assertEqual(rules["SUPPORTING__PURPOSE_COVERAGE"]["source_mapping"]["status"], "mapped")
        self.assertEqual(rules["SUPPORTING__GOODS_FOL_PURPOSE"]["source_mapping"]["status"], "mapped")
        self.assertEqual(rules["SUPPORTING__PURPOSE_COVERAGE"]["source_mapping_rows"][0]["source_row"], 57)
        self.assertEqual(rules["SUPPORTING__GOODS_FOL_PURPOSE"]["source_mapping_rows"][0]["source_row"], 60)
        self.assertEqual(rules["SUPPORTING__PURPOSE_COVERAGE"]["source_definition"]["sub_rules"][0]["seq"], 5)
        self.assertEqual(rules["SUPPORTING__GOODS_FOL_PURPOSE"]["source_definition"]["sub_rules"][0]["seq"], 8)
        self.assertIn("不以提款用途涵盖商品或商品间一致代替本项",
                      captured["questions"]["SUPPORTING__GOODS_FOL_PURPOSE"])
        self.assertIn("不以缺服务合同否定货款覆盖", captured["questions"]["SUPPORTING__PURPOSE_COVERAGE"])
        self.assertEqual(set(result["items"]), set(rules))


if __name__ == "__main__":
    unittest.main()
