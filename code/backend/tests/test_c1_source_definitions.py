import json
import copy
import runpy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.business_review.c1_rule_review import _checklist_rules, review_rules


class C1SourceDefinitionTests(unittest.TestCase):
    def test_numbered_rule_baseline_enters_existing_review_without_setting_final_risk(self):
        finding = {'finding_id': 'R13S01', 'rule_id': 'R13S01', 'rule_name': '支付账号',
                   'status': 'needs_review', 'raw_status': 'warn'}
        task = SimpleNamespace(id=7, task_code='SYNTHETIC', borrower='fixture',
                               drawdown_currency='CNY', drawdown_amount='1', documents=[])
        captured = []

        def decide(state, questions, client):
            captured.append((json.loads(state), questions))
            return {'items': {'R13S01': {'status': 'needs_review', 'route': 'deepseek', 'trace': []}}}

        with patch('app.business_review.c1_rule_review.decide', side_effect=decide):
            result = review_rules(task, [finding], None)
        self.assertEqual(len(captured), 1)
        state, questions = captured[0]
        self.assertEqual(state['rules'][0]['risk_baseline']['level'], 'medium')
        self.assertIn('可升为高风险', questions[0].proposition)
        self.assertIsNone(result['items']['R13S01'].get('risk_level'))

    def test_source_catalog_contains_all_groups_and_subrules(self):
        source = Path(__file__).resolve().parents[3] / "database" / "material" / "checklist_rules.json"
        catalog = _checklist_rules()
        self.assertEqual(len(catalog), 33)
        self.assertEqual(sum(len(rule.get("sub_rules", [])) for rule in catalog.values()), 86)
        self.assertEqual(source.name, "checklist_rules.json")

    def test_business_states_receive_full_source_rule_or_explicit_unmapped_reason(self):
        findings = [
            {'finding_id': "DRAWDOWN__DATE", "rule_id": "DRAWDOWN__DATE", "rule_name": "日期", "status": "pass", "raw_status": "pass"},
            {'finding_id': "SUPPORTING__PURPOSE_COVERAGE", "rule_id": "SUPPORTING__PURPOSE_COVERAGE", "rule_name": "用途覆盖", "status": "fail", "raw_status": "fail"},
            {'finding_id': "PARSING_READY", "rule_id": "PARSING_READY", "rule_name": "旧解析门禁", "status": "needs_review", "raw_status": "warn"},
            {'finding_id': "COMPLIANCE__REGULATION", "rule_id": "COMPLIANCE__REGULATION", "rule_name": "法规", "status": "not_applicable", "raw_status": "skip"},
            {'finding_id': "OCR_PARSE_QUALITY_REVIEW", "rule_id": "OCR_PARSE_QUALITY_REVIEW", "tier": "parse_quality", "rule_name": "OCR质量",
             "status": "needs_review", "raw_status": "warn"},
        ]
        task = SimpleNamespace(id=7, task_code="SYNTHETIC", borrower="fixture", drawdown_currency="CNY",
                               drawdown_amount="1", documents=[])
        captured = []

        def decide(state, questions, client, **kwargs):
            payload = json.loads(state)
            captured.append({"rules": payload["rules"], "questions": questions})
            return {"items": {rule["rule_id"]: {"status": "needs_review", "route": "deepseek", "trace": []}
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
            {'finding_id': "SUPPORTING__PURPOSE_COVERAGE", "rule_id": "SUPPORTING__PURPOSE_COVERAGE", "rule_name": "用途覆盖",
             "status": "warn", "raw_status": "warn", "why": "用途与商品需独立核对",
             "suggestion": "按第57行判断"},
            {'finding_id': "SUPPORTING__GOODS_FOL_PURPOSE", "rule_id": "SUPPORTING__GOODS_FOL_PURPOSE", "rule_name": "FOL商品用途",
             "status": "warn", "raw_status": "warn", "why": "商品与适用FOL用途需核对",
             "suggestion": "按第60行判断"},
        ]
        task = SimpleNamespace(id=8, task_code="SYNTHETIC", borrower="fixture",
                               drawdown_currency="CNY", drawdown_amount="1", documents=[])
        captured = {}

        def decide(state, questions, client, **kwargs):
            payload = json.loads(state)
            captured.setdefault("payload", {"rules": []})["rules"].extend(payload["rules"])
            captured.setdefault("questions", {}).update({question.id: question.proposition for question in questions})
            return {"items": {rule["rule_id"]: {"status": "needs_review", "trace": []}
                               for rule in payload["rules"]}}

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

    def test_goods_execution_ownership_is_unique_only_for_present_aliases(self):
        from app.business_review.c1_rule_review import _source_rule
        goods_id = "SUPPORTING__GOODS_OR_SERVICE"
        aliases = {"SUPPORTING__PURPOSE_COVERAGE": 5, "SUPPORTING__GOODS_FOL_PURPOSE": 8}
        original = copy.deepcopy(_source_rule(goods_id))
        task = SimpleNamespace(id=9, task_code="OWNERSHIP", borrower="fixture",
                               drawdown_currency="CNY", drawdown_amount="1", documents=[])
        for present in ([], list(aliases)[:1], list(aliases)[1:], list(aliases)):
            with self.subTest(aliases=present):
                findings = [{'finding_id': rid, "rule_id": rid, "status": "needs_review"}
                            for rid in [goods_id, *present]]
                captured, propositions = {}, {}
                def decide(state, questions, client, **kwargs):
                    # Inspect the actual SDK context, across every transport batch.
                    payload = json.loads(state)
                    captured.update({r["rule_id"]: r for r in payload["rules"]})
                    propositions.update({q.id: q.proposition for q in questions})
                    return {"items": {q.id: {"status": "needs_review"} for q in questions}}
                with patch("app.business_review.c1_rule_review.decide", side_effect=decide):
                    result = review_rules(task, findings, None)
                self.assertEqual(set(result["items"]), {goods_id, *present})
                ownership = [sub["seq"] for rule in captured.values()
                             for sub in rule["source_definition"]["sub_rules"]]
                self.assertEqual(sorted(ownership), list(range(1, 10)))
                goods = captured[goods_id]
                self.assertEqual({s["seq"] for s in goods["source_definition"]["sub_rules"]},
                                 set(range(1, 10)) - {aliases[rid] for rid in present})
                self.assertEqual(goods["source_mapping_rows"], original["mapping_rows"])
                self.assertEqual(next(s for s in goods["source_definition"]["sub_rules"]
                                      if s["seq"] == 7)["must_do"], 1)
                self.assertIn(6, {s["seq"] for s in goods["source_definition"]["sub_rules"]})
                if present:
                    self.assertEqual(goods["source_definition_original"], original["source_definition"])
                    self.assertIn("不重复执行移交项", propositions[goods_id])
                else:
                    self.assertNotIn("source_definition_original", goods)
        self.assertEqual(_source_rule(goods_id), original)

    def test_sdk_subrule_assessments_survive_alias_execution_and_group_writeback(self):
        import httpx
        from app.assistant_business import _normalize
        from app.business_review.c1 import C1Client

        ids = ["SUPPORTING__GOODS_OR_SERVICE", "SUPPORTING__PURPOSE_COVERAGE",
               "SUPPORTING__GOODS_FOL_PURPOSE"]
        task = SimpleNamespace(id=11, task_code="SUBRULES", borrower="fixture",
                               drawdown_currency="CNY", drawdown_amount="1", documents=[])
        findings = [{'finding_id': rid, "rule_id": rid, "status": "pass", "raw_status": "pass",
                     "why": "synthetic original calculation"} for rid in ids]
        captured = {}

        def sdk(operation, payload, *, model):
            items = []
            for item in payload["items"]:
                rule = item["rule_result"]
                captured[item["id"]] = rule
                assessments = [{"seq": sub["seq"],
                    "status": "needs_review" if sub["seq"] == 7 else "pass",
                    "reason": "specific applicability gap" if sub["seq"] == 7 else "synthetic evidence",
                    "evidence_refs": []} for sub in rule["source_definition"]["sub_rules"]]
                items.append({"id": item["id"],
                    "status": "needs_review" if item["id"] == ids[0] else "pass",
                    "reason": "AI group judgment", "subrule_results": assessments})
            return _normalize(operation, payload, {"items": items}, [])

        client = C1Client()

        with patch("app.business_review.c1.run_business_analysis", side_effect=sdk):
            result = review_rules(task, findings, client)

        remaining = [1, 2, 3, 4, 6, 7, 9]
        self.assertEqual([s["seq"] for s in captured[ids[0]]["source_definition"]["sub_rules"]], remaining)
        self.assertEqual([s["seq"] for s in captured[ids[0]]["source_definition_original"]["sub_rules"]],
                         list(range(1, 10)))
        for finding in findings:
            rid = finding["rule_id"]
            expected = remaining if rid == ids[0] else [5] if rid == ids[1] else [8]
            row = result["items"][rid]
            self.assertEqual([s["seq"] for s in row["subrule_results"]], expected)
            self.assertEqual(finding["c1_review"]["subrule_results"], row["subrule_results"])
            self.assertEqual(finding["c1"]["items"][rid]["subrule_results"], row["subrule_results"])
            self.assertEqual(finding["rule_result_before_c1"]["status"], "pass")
            # The fixture has no source quotations: retain the actual analysis,
            # while keeping its unsupported pass as an unresolved verdict.
            self.assertEqual(row["status"], "needs_review")
            self.assertNotIn("service_error", row)
        self.assertEqual(findings[0]["status"], "needs_review")
        self.assertEqual(findings[0]["c1_review"]["subrule_results"][5]["status"], "needs_review")

    def test_payment_method_open_source_semantics_reach_sdk_and_can_be_rebuilt(self):
        import httpx
        from app.business_review.c1 import C1Client
        from app.business_review.c1_rule_review import _finding_source_rows
        root = Path(__file__).resolve().parents[3]
        refresh = runpy.run_path(str(root / "code/backend/scripts/refresh_payment_method_source.py"))
        logic = refresh["PAYMENT_METHOD_LOGIC"]
        catalog_rule = _checklist_rules()["SUPPORTING__PAYMENT_METHOD"]
        mapping_row = next(row for row in _finding_source_rows() if row["source_row"] == 87)
        self.assertEqual(catalog_rule["sub_rules"][0]["logic"], logic)
        self.assertEqual(mapping_row["source_logic"], logic)
        self.assertIn("等合规方式", mapping_row["source_cells"]["E"])
        self.assertIn("examples, not a closed enumeration", logic)
        self.assertIn("payment_terms != payment_method", logic)
        # Rebuild from a stale generated logic and verify repeated runs are stable.
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            paths = ["database/material/checklist_rules.json",
                     "docs/integration/第八套规则到网站finding映射-20261026.json"]
            for path in paths:
                source = json.loads((root / path).read_text(encoding="utf-8"))
                raw = json.dumps(source, ensure_ascii=False).replace(logic, "stale closed enum")
                output = target / path
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(raw, encoding="utf-8")
            refresh["refresh"](target)
            first = [(target / path).read_bytes() for path in paths]
            refresh["refresh"](target)
            self.assertEqual(first, [(target / path).read_bytes() for path in paths])
            for path in paths:
                self.assertEqual(json.loads((target / path).read_text(encoding="utf-8")),
                                 json.loads((root / path).read_text(encoding="utf-8")))
        document = SimpleNamespace(doc_code="CONTRACT-1", type_code="COMMERCIAL_CONTRACT",
            pdf_file=None, field_sources={}, field_verifications=[],
            fields={"payment_terms": "O/A 90 days from B/L date"})
        task = SimpleNamespace(id=10, task_code="PAYMENT", borrower="fixture",
            drawdown_currency="CNY", drawdown_amount="1", documents=[document])
        rid = "SUPPORTING__PAYMENT_METHOD"
        findings = [{'finding_id': rid, "rule_id": rid, "status": "not_applicable", "raw_status": "skip"}]
        client = C1Client()
        answer = {"items": [{"id": rid, "status": "needs_review", "reason": "fixture"}],
                  "model_trace": [], "error": None}
        with patch("app.business_review.c1.run_business_analysis", return_value=answer) as sdk:
            result = review_rules(task, findings, client)
        payload = sdk.call_args.args[1]
        self.assertIn(logic, payload["items"][0]["definition"])
        self.assertEqual(payload["rules"][0]["source_definition"]["sub_rules"][0]["logic"], logic)
        self.assertIn("payment_terms", payload["documents"][0]["fields"])
        self.assertNotIn("payment_method", payload["documents"][0]["fields"])
        self.assertEqual(result["items"][rid]["status"], "needs_review")

    def test_amount_comparison_subrules_keep_independent_source_directions(self):
        rule = _checklist_rules()["SUPPORTING__AMOUNT"]
        subrules = {item["seq"]: item for item in rule["sub_rules"]}
        seq1 = subrules[1]["logic"]
        seq2 = subrules[2]["logic"]
        self.assertIn("PAYMENT_INSTRUCTION.amount <= PROFORMA_INVOICE.amount", seq1)
        self.assertIn("<= CUSTOMS_DECLARATION.amount", seq1)
        self.assertIn("<= WAYBILL.amount", seq1)
        self.assertIn("<= COMMERCIAL_ORDER.amount", seq1)
        self.assertIn("<= COMMERCIAL_CONTRACT.amount", seq1)
        self.assertNotIn("PROFORMA_INVOICE.amount <= CUSTOMS_DECLARATION.amount", seq1)
        self.assertNotIn("CUSTOMS_DECLARATION.amount <= WAYBILL.amount", seq1)
        self.assertEqual(seq2, "assert COMMERCIAL_CONTRACT.amount >= COMMERCIAL_ORDER.amount >= PROFORMA_INVOICE.amount")


if __name__ == "__main__":
    unittest.main()
