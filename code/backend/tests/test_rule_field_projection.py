import unittest
from types import SimpleNamespace

from app.parsing.rule_fields import RULE_FIELD_SCHEMA_VERSION, project_rule_fields, rule_field_catalog
from app.rule_engine.runner import build_bundle


class RuleFieldProjectionTests(unittest.TestCase):
    def test_projection_keeps_unresolved_field_without_blocking_other_fields(self):
        fields = {
            "amount": "100000",
            "currency": "USD",
            "_parsing": {"fields": {
                "amount": {"status": "accepted", "machine": {"raw_value": "USD 100,000", "source": {"page": 2}}},
                "currency": {"status": "needs_review", "machine": {"raw_value": "USD", "source": {"page": 2}}},
            }},
        }
        projection = project_rule_fields("DRAWDOWN_INSTRUCTION", fields)
        self.assertEqual(projection["amount"]["status"], "accepted")
        self.assertEqual(projection["currency"]["status"], "needs_review")
        self.assertEqual(projection["amount"]["mapping_version"], RULE_FIELD_SCHEMA_VERSION)
        self.assertEqual(projection["amount"]["source_field_keys"], ["amount"])

    def test_bundle_preserves_legacy_rule_keys(self):
        document = SimpleNamespace(type_code="DRAWDOWN_INSTRUCTION", fields={"amount": "100"}, field_sources={})
        bundle = build_bundle([document])
        self.assertEqual(bundle.first("DRAWDOWN_INSTRUCTION")["amount"], "100")

    def test_bundle_uses_selected_working_value_and_preserves_quality_diagnostics(self):
        document = SimpleNamespace(
            type_code="DRAWDOWN_INSTRUCTION",
            fields={
                "amount": "100",
                "currency": "USD",
                "_rule_fields": {
                    "amount": {"value": "200", "status": "accepted", "source_field_keys": ["amount"]},
                    "currency": {"value": "USD", "status": "conflict", "source_field_keys": ["currency", "currency_2"]},
                },
            },
            field_sources={},
        )
        bundle = build_bundle([document])
        self.assertEqual(bundle.first("DRAWDOWN_INSTRUCTION")["amount"], "100")
        self.assertEqual(bundle.first("DRAWDOWN_INSTRUCTION")["currency"], "USD")
        self.assertEqual(bundle.first("DRAWDOWN_INSTRUCTION")["_rule_fields"]["amount"]["value"], "100")
        self.assertEqual(document.fields["_rule_fields"]["currency"]["status"], "conflict")

    def test_bundle_without_selected_working_value_uses_existing_flat_value(self):
        document = SimpleNamespace(
            type_code="DRAWDOWN_INSTRUCTION",
            fields={"amount": None, "_rule_fields": {
                "amount": {"value": None, "status": "conflict", "source_field_keys": ["amount", "amount_2"]},
            }},
            field_sources={},
        )
        bundle = build_bundle([document])
        self.assertIsNone(bundle.first("DRAWDOWN_INSTRUCTION")["amount"])
        self.assertIsNone(bundle.first("DRAWDOWN_INSTRUCTION")["_rule_fields"]["amount"]["value"])

    def test_projection_reads_source_from_machine_audit(self):
        fields = {
            "amount": "100",
            "_parsing": {"fields": {
                "amount": {"status": "accepted", "machine": {"raw_value": "100", "source": {"page": 3}}},
            }},
        }
        projection = project_rule_fields("DRAWDOWN_INSTRUCTION", fields)
        self.assertEqual(projection["amount"]["source"], {"page": 3})

    def test_label_alias_can_map_differently_named_parser_field(self):
        fields = {
            "numeric_value": "100000",
            "_parsing": {"fields": {
                "numeric_value": {"status": "accepted", "machine": {"label": "数额", "raw_value": "USD 100,000"}},
            }},
        }
        projection = project_rule_fields("DRAWDOWN_INSTRUCTION", fields)
        self.assertEqual(projection["amount"]["value"], "100000")
        self.assertEqual(projection["amount"]["mapping_method"], "deterministic_alias")

    def test_catalog_contains_workbook_business_aliases(self):
        amount = next(item for item in rule_field_catalog("DRAWDOWN_INSTRUCTION") if item["rule_field"] == "amount")
        self.assertIn("提款金额", amount["aliases"])

    def test_projection_separates_working_value_from_suggestion_and_origin(self):
        fields = {
            "amount": "100000",
            "_parsing": {"fields": {
                "amount": {"status": "accepted", "machine": {
                    "value": "100000", "suggested_value": "100000",
                    "value_origin": "ai", "verification_status": "needs_review",
                    "confidence": 0.4, "reason": "SDK chose the contract total", "reminder": ["核对含税口径"],
                    "evidence_refs": [{"page": 2, "bbox": [.1, .2, .3, .4]}],
                }},
            }},
        }
        entry = project_rule_fields("DRAWDOWN_INSTRUCTION", fields)["amount"]
        self.assertEqual(entry["value"], "100000")
        self.assertEqual(entry["suggested_value"], "100000")
        self.assertEqual(entry["value_origin"], "ai")
        self.assertEqual(entry["verification_status"], "needs_review")
        self.assertEqual(entry["confidence"], 0.4)
        self.assertEqual(entry["reason"], "SDK chose the contract total")
        self.assertEqual(entry["reminder"], ["核对含税口径"])
        self.assertEqual(entry["evidence_refs"], [{"page": 2, "bbox": [.1, .2, .3, .4]}])

    def test_unresolved_field_carries_origin_and_state_without_a_value(self):
        projection = project_rule_fields("DRAWDOWN_INSTRUCTION", {"currency": "CNY"})
        amount = projection["amount"]
        self.assertIsNone(amount["value"])
        self.assertIsNone(amount["suggested_value"])
        self.assertEqual(amount["value_origin"], "unknown")
        self.assertEqual(amount["verification_status"], "missing")
        self.assertIn("suggested_value", amount, "no-candidate is null, not a missing key")

    def test_suggestion_alone_does_not_become_the_working_value(self):
        fields = {"_parsing": {"fields": {
            "amount": {"status": "needs_review", "machine": {"suggested_value": "100000"}}}}}
        entry = project_rule_fields("DRAWDOWN_INSTRUCTION", fields)["amount"]
        self.assertEqual(entry["suggested_value"], "100000")
        self.assertIsNone(entry["value"])
        self.assertEqual(entry["verification_status"], "needs_review")

    def test_legacy_accepted_state_is_reported_as_verified_and_status_is_preserved(self):
        fields = {"amount": "1", "_parsing": {"fields": {
            "amount": {"status": "accepted", "machine": {"verification_status": "accepted"}}}}}
        entry = project_rule_fields("DRAWDOWN_INSTRUCTION", fields)["amount"]
        self.assertEqual(entry["verification_status"], "verified")
        self.assertEqual(entry["status"], "accepted")

    def test_conflict_on_one_field_leaves_independent_fields_readable(self):
        fields = {
            "amount": "100", "currency": "USD", "lender_branch": "上海分行",
            "_parsing": {"fields": {
                "amount": {"status": "conflict", "machine": {"raw_value": "100"}},
                "currency": {"status": "accepted", "machine": {"raw_value": "USD"}},
                "lender_branch": {"status": "accepted", "machine": {"raw_value": "上海分行"}},
            }},
        }
        projection = project_rule_fields("DRAWDOWN_INSTRUCTION", fields)
        self.assertEqual(projection["amount"]["verification_status"], "conflict")
        self.assertEqual(projection["currency"]["value"], "USD")
        self.assertEqual(projection["lender_branch"]["value"], "上海分行")


    def test_document_quality_is_diagnostics_not_a_blocking_verdict(self):
        # Consensus 2026-10-26 §二.1: what is not settled yet is reported as a fact, and it never
        # removes other fields or turns the document into a global gate.
        from app.parsing.pipeline import _project_document_fields
        document = {
            "type_code": "DRAWDOWN_INSTRUCTION",
            "issues": ["SEMANTIC_OUTPUT_TRUNCATED"],
            "fields": [
                {"key": "amount", "label": "金额", "value": "100", "status": "accepted",
                 "required": True, "data_type": "money"},
                {"key": "currency", "label": "币种", "value": None, "status": "conflict",
                 "required": True, "data_type": "currency_code"},
            ],
        }
        _project_document_fields(document)
        self.assertEqual(document["quality"]["unresolved_required"], ["currency"])
        self.assertEqual(document["quality"]["pending"], ["currency"])
        self.assertEqual(document["quality"]["errors"], ["SEMANTIC_OUTPUT_TRUNCATED"])
        self.assertEqual(document["rule_fields"]["amount"]["value"], "100")
        self.assertIsNone(document["rule_fields"]["currency"]["value"])
        self.assertEqual(document["rule_fields"]["currency"]["verification_status"], "conflict")
        # The unsettled field must not take its neighbours' values away.
        self.assertEqual(document["rule_fields"]["lender_branch"]["verification_status"], "missing")


if __name__ == "__main__":
    unittest.main()
