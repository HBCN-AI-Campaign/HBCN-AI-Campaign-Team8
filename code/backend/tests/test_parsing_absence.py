"""Unresolved fields must state why, and never report an OCR failure as absence."""
import unittest

from app.parsing.pipeline import (
    ABSENCE_LOW_SCORE, ABSENCE_NOT_PRESENT, ABSENCE_OBSCURED, ABSENCE_UNKNOWN,
    ABSENCE_UNREADABLE, ABSENCE_UNVERIFIED, absence_kind, resolve,
)


def spec(**overrides):
    base = dict(key="amount", label="提款金额", data_type="money", required=True)
    return {**base, **overrides}


def candidate(value=None, issues=(), evidence=False, visual_state="not_checked", method="ocr_semantic"):
    return dict(normalized_value=value, issues=list(issues), visual_state=visual_state, method=method,
                evidence=[dict(block_id="p1b1")] if evidence else [],
                source=dict(page=1, bbox=[0.1, 0.1, 0.2, 0.2]) if evidence else None,
                raw_value="x" if evidence else None)


class AbsenceKindTests(unittest.TestCase):
    def test_no_candidate_and_page_read_is_not_present(self):
        self.assertEqual(absence_kind(spec(), []), ABSENCE_NOT_PRESENT)

    def test_page_failure_without_evidence_is_unreadable_not_absent(self):
        self.assertEqual(absence_kind(spec(), [], page_failed=True), ABSENCE_UNREADABLE)

    def test_low_score_candidate_is_low_score(self):
        self.assertEqual(
            absence_kind(spec(), [candidate(issues=["LOW_OCR_SCORE", "NO_VALUE"], evidence=True)]),
            ABSENCE_LOW_SCORE)

    def test_ambiguous_visual_state_is_obscured(self):
        self.assertEqual(
            absence_kind(spec(), [candidate(issues=["VISUAL_AMBIGUOUS"], evidence=True, visual_state="ambiguous")]),
            ABSENCE_OBSCURED)

    def test_read_failure_code_is_never_downgraded_to_not_present(self):
        self.assertEqual(
            absence_kind(spec(), [candidate(issues=["OCR_REQUEST_FAILED", "EVIDENCE_MISSING_OR_UNKNOWN"])]),
            ABSENCE_UNREADABLE)

    def test_unreadable_wins_over_page_failure_only_when_evidenced(self):
        # A located candidate proves the page text was readable, so a sibling page
        # failure must not relabel this field as unreadable.
        self.assertEqual(
            absence_kind(spec(), [candidate(issues=["NO_VALUE"], evidence=True)], page_failed=True),
            ABSENCE_NOT_PRESENT)

    def test_only_value_absence_codes_are_not_present(self):
        self.assertEqual(
            absence_kind(spec(), [candidate(issues=["EVIDENCE_MISSING_OR_UNKNOWN", "NO_VALUE"])]),
            ABSENCE_NOT_PRESENT)

    def test_unclassified_candidate_is_unknown(self):
        self.assertEqual(absence_kind(spec(), [candidate(issues=["STRUCTURE_PAGE_INCOMPLETE"])]), ABSENCE_UNKNOWN)

    def test_accepted_and_conflict_fields_carry_no_absence_kind(self):
        accepted = resolve(spec(), [candidate(value="100", evidence=True)])
        self.assertEqual(accepted["status"], "accepted")
        self.assertIsNone(accepted["absence_kind"])
        conflict = resolve(spec(), [candidate(value="100", evidence=True), candidate(value="200", evidence=True)])
        self.assertEqual(conflict["status"], "conflict")
        self.assertIsNone(conflict["absence_kind"])

    def test_missing_field_exposes_absence_kind(self):
        field = resolve(spec(), [], page_failed=False)
        self.assertEqual(field["status"], "missing")
        self.assertEqual(field["value"], None)
        self.assertEqual(field["absence_kind"], ABSENCE_NOT_PRESENT)

    def test_page_failed_run_marks_fields_unreadable_not_empty(self):
        field = resolve(spec(), [candidate(issues=["TEXTIN_UPLOAD_NOT_AUTHORIZED"])], page_failed=True)
        self.assertEqual(field["absence_kind"], ABSENCE_UNREADABLE)
        self.assertIsNone(field["value"])

    def test_visual_unverified_constant_is_distinct(self):
        self.assertEqual(len({ABSENCE_NOT_PRESENT, ABSENCE_LOW_SCORE, ABSENCE_OBSCURED,
                              ABSENCE_UNREADABLE, ABSENCE_UNKNOWN, ABSENCE_UNVERIFIED}), 6)


if __name__ == "__main__":
    unittest.main()