"""Acceptance cases prepared for the next authorized regression window; not run."""
import unittest

from app.business_review.completion_gate import blocking_reason, completion_blockers


class CompletionGateTests(unittest.TestCase):
    def test_old_resolution_does_not_clear_hard_failure(self):
        finding = {"tier": "strong_rule", "status": "fail", "resolution": {"action": "approve_exception"}}
        self.assertIsNotNone(blocking_reason(finding))
        self.assertEqual(completion_blockers([finding]), [finding])

    def test_unresolved_raw_failure_blocks_even_when_c1_downgrades_to_review(self):
        finding = {"tier": "c1_initial_review", "status": "needs_review", "raw_status": "fail",
                   "hard_rule_difference": True, "resolution": None}
        self.assertIn("原确定性失败", blocking_reason(finding))

    def test_missing_evidence_and_unverified_input_cannot_be_acknowledged(self):
        for finding in [
            {"automation_blocked": True},
            {"tier": "parse_quality", "status": "needs_review"},
            {"rule_id": "PARSING_READY", "status": "needs_review"},
            {"rule_id": "FACILITY_APPLICABILITY", "status": "needs_review"},
            {"status": "needs_review", "why": "缺少必需支付指令"},
        ]:
            with self.subTest(finding=finding):
                finding["resolution"] = {"action": "acknowledge"}
                self.assertIsNotNone(blocking_reason(finding))

    def test_semantic_review_and_confirmed_business_conflict_keep_human_route(self):
        self.assertIsNone(blocking_reason({"tier": "semantic_c1", "status": "needs_review"}))
        self.assertIsNone(blocking_reason({"status": "needs_review", "business_conflict": "policy"}))

    def test_new_verified_pass_can_complete(self):
        self.assertFalse(completion_blockers([{"tier": "strong_rule", "status": "pass"}]))
