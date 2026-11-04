"""A missing SDK field value is a partial failure; explicit null is a decision."""
import unittest

from app.assistant_business import _normalize


class FieldValuePresenceTests(unittest.TestCase):
    def test_missing_value_preserves_prior_value_while_valid_sibling_continues(self):
        payload = {"items": [
            {"id": "SYNTHETIC:tenor", "current_value": "previous", "value_origin": "code"},
            {"id": "SYNTHETIC:currency", "current_value": None},
        ]}
        result = _normalize("field_resolution", payload, {"items": [
            {"id": "SYNTHETIC:tenor", "verification_status": "needs_review", "reason": "Unresolved"},
            {"id": "SYNTHETIC:currency", "value": "CNY", "verification_status": "needs_review", "reason": "Source"},
        ]}, [])

        missing, valid = result["items"]
        self.assertEqual(missing["error"], "invalid_item")
        self.assertEqual(missing["value"], "previous")
        self.assertEqual(missing["value_origin"], "code")
        self.assertEqual(valid["value"], "CNY")
        self.assertEqual(valid["value_origin"], "ai")
        self.assertNotIn("error", valid)
        self.assertEqual(result["error"], "invalid_items:SYNTHETIC:tenor")
        self.assertIn({"field": "value", "type": "missing"}, result["model_trace"][0]["fields"])

    def test_explicit_null_is_valid_for_each_unresolved_state(self):
        payload = {"items": [{"id": "SYNTHETIC:tenor", "current_value": "previous"}]}
        for status in ("needs_review", "missing", "conflict", "unreadable"):
            with self.subTest(status=status):
                result = _normalize("field_resolution", payload, {"items": [
                    {"id": "SYNTHETIC:tenor", "value": None,
                     "verification_status": status, "reason": "No supported working value"},
                ]}, [])
                self.assertIsNone(result["error"])
                self.assertIsNone(result["items"][0]["value"])
                self.assertEqual(result["items"][0]["value_origin"], "ai")
                self.assertEqual(result["items"][0]["verification_status"], status)
                self.assertNotIn("error", result["items"][0])
