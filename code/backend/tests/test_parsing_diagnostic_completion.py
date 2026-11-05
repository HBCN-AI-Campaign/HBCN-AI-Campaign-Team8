"""Diagnostic source markers never waive missing originals or business blockers."""
import unittest
from app.business_review.service import _finding
from app.business_review.completion_gate import blocking_reason
from app.rule_engine.base import RuleResult, Status

class DiagnosticCompletionTests(unittest.TestCase):
    def test_explicit_field_only_diagnostic_is_visible_without_disposition(self):
        row = _finding(RuleResult('PARSING_READY', '识别提示', 'F', Status.WARN,
                                  field_verification_only=True))
        self.assertEqual(row['status'], 'needs_review')
        self.assertFalse(row['requires_resolution'])
        self.assertIsNone(blocking_reason(row))

    def test_unmarked_legacy_and_real_evidence_errors_remain_blocking(self):
        for extra in ({}, {'field_verification_only': False},
                      {'field_verification_only': True, 'automation_blocked': True},
                      {'field_verification_only': True, 'completion_cause': 'required_evidence_missing'}):
            self.assertIsNotNone(blocking_reason({'rule_id': 'PARSING_READY', 'status': 'needs_review', **extra}))

    def test_marker_cannot_waive_facility_or_hard_failure(self):
        for row in ({'rule_id': 'FACILITY_APPLICABILITY', 'status': 'needs_review'},
                    {'rule_id': 'PARSING_READY', 'status': 'fail', 'tier': 'strong_rule'}):
            self.assertIsNotNone(blocking_reason({**row, 'field_verification_only': True}))
