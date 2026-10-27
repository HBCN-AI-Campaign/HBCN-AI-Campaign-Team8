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


if __name__ == "__main__":
    unittest.main()
