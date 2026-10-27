"""Value/source-bound human assertions; isolated SQLite, no model or OCR I/O."""
import unittest
from copy import deepcopy
from types import SimpleNamespace

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app import models
from app.business_review.verifications import effective_statuses, record, resolved_keys
from app.database import Base


class VerificationBindingTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.db = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.user = models.User(username="binding-reviewer", display_name="Reviewer",
                                hashed_password="unused", role=models.Role.REVIEWER)
        self.task = models.ReviewTask(task_code="BOUND-1", borrower="Synthetic",
                                     drawdown_currency="USD", drawdown_amount=100)
        self.doc = models.Document(doc_code="DD", type_code=models.DocumentType.DRAWDOWN_INSTRUCTION,
            fields={"amount": "100", "_parsing": {"source_sha256": "source-one", "fields": {
                "amount": {"status": "needs_review", "final_value": "100"}}}},
            field_sources={"amount": {"page": 1, "bbox": [.1, .1, .2, .2]}}, pdf_file="uploads/one.pdf")
        self.task.documents.append(self.doc)
        self.db.add_all([self.user, self.task])
        self.db.flush()

    def assert_status(self, expected, rows):
        self.assertEqual(effective_statuses(self.doc, rows), expected)

    def confirm(self, status=models.VerificationStatus.CONFIRMED):
        return record(self.db, task=self.task, doc_id=self.doc.id, field_key="amount",
                      status=status, actor=self.user, source_ref="原文依据")

    def test_confirmed_low_confidence_clears_only_resolvable_quality_not_missing_location(self):
        from app.business_review.service import _parse_quality_findings, eager_load_verifications
        self.doc.field_sources = {"amount": {"page": 1, "bbox": [.1, .1, .2, .2], "confidence": .6}}
        self.assertEqual(len(_parse_quality_findings(self.task)), 1)
        self.confirm()
        eager_load_verifications(self.db, self.task)
        self.assertEqual(_parse_quality_findings(self.task), [])
        self.doc.field_sources = {"amount": {"page": 1}}
        self.confirm()
        eager_load_verifications(self.db, self.task)
        self.assertEqual(len(_parse_quality_findings(self.task)), 1)

    def test_facility_consumer_sees_bound_confirmation_without_changing_receipt(self):
        from app.business_review.verifications import facility_dtos
        from app.business_review.service import eager_load_verifications
        self.doc.fields = {**self.doc.fields, "_parsing": {"fields": {"amount": {
            "status": "needs_review", "final_value": "50", "machine": {
                "key": "amount", "value": "50", "status": "needs_review"}}}}}
        receipt = deepcopy(self.doc.fields["_parsing"])
        self.confirm()
        eager_load_verifications(self.db, self.task)
        field = facility_dtos([self.doc])[0]["fields"][0]
        self.assertEqual((field["value"], field["status"]), ("100", "confirmed"))
        self.assertEqual(self.doc.fields["_parsing"], receipt)
        self.doc.fields = {**self.doc.fields, "amount": "200"}
        self.assertEqual(facility_dtos([self.doc])[0]["fields"][0]["status"], "needs_review")

    def test_suggested_value_is_prefilled_separately_from_effective_fact(self):
        from app.business_review.verifications import field_decisions
        self.doc.fields = {"amount": None, "_parsing": {"fields": {"amount": {
            "status": "needs_review", "final_value": None, "machine": {
                "suggested_value": "100", "selected_candidate_id": "candidate-1"}}}}}
        decision = field_decisions(self.doc)["amount"]
        self.assertEqual(decision["suggested_value"], "100")
        self.assertIsNone(decision["effective_value"])
        self.assertEqual(decision["verification_status"], "needs_review")

    def test_value_change_expires_confirmation_and_preserves_receipt_and_human_source(self):
        receipt = deepcopy(self.doc.fields["_parsing"])
        row = self.confirm()
        self.assert_status({"amount": "confirmed"}, [row])
        self.assertEqual(row.source_ref, "原文依据")
        self.assertEqual(self.doc.fields["_parsing"], receipt)
        self.doc.fields = {**self.doc.fields, "amount": "200"}
        self.assert_status({}, [row])
        self.assertNotIn((self.doc.id, "amount"), resolved_keys(self.db, self.task.id))
        replacement = self.confirm()
        self.assert_status({"amount": "confirmed"}, [row, replacement])
        self.assertEqual(self.doc.fields["_parsing"], receipt)

    def test_changed_source_receipt_or_original_expires_same_value(self):
        row = self.confirm()
        for attribute, replacement in [
            ("field_sources", {"amount": {"page": 2, "bbox": [.1, .1, .2, .2]}}),
            ("fields", {**self.doc.fields, "_parsing": {"source_sha256": "source-two"}}),
            ("pdf_file", "uploads/two.pdf"),
        ]:
            original = getattr(self.doc, attribute)
            setattr(self.doc, attribute, replacement)
            self.assert_status({}, [row])
            setattr(self.doc, attribute, original)
            self.assert_status({"amount": "confirmed"}, [row])

    def test_absent_masked_are_bound_without_requiring_a_value(self):
        self.doc.fields = {**self.doc.fields, "amount": None}
        for status in (models.VerificationStatus.ABSENT_IN_SOURCE, models.VerificationStatus.MASKED_IN_SOURCE):
            row = self.confirm(status)
            self.assert_status({"amount": status.value}, [row])
            self.doc.fields = {**self.doc.fields, "amount": "100"}
            self.assert_status({}, [row])
            self.doc.fields = {**self.doc.fields, "amount": None}

    def test_no_unbound_legacy_confirmation_for_unverified_or_modified_value(self):
        row = SimpleNamespace(id=3, field_key="amount", status="confirmed")
        self.assert_status({}, [row])
        self.doc.fields = {**self.doc.fields, "_parsing": {"fields": {
            "amount": {"status": "accepted", "final_value": "100"}}}}
        self.assert_status({"amount": "confirmed"}, [row])
        self.doc.fields = {**self.doc.fields, "amount": "200"}
        self.assert_status({}, [row])
        self.doc.fields = {"amount": "200"}
        self.assert_status({}, [row])

    def test_latest_expired_assertion_never_revives_old_one(self):
        first = self.confirm()
        self.doc.fields = {**self.doc.fields, "amount": "200"}
        second = self.confirm()
        self.doc.fields = {**self.doc.fields, "amount": "100"}
        self.assert_status({}, [first, second])

    def test_pure_consumer_does_not_lazy_load_records(self):
        self.confirm()
        statements = []
        def observe(*args):
            statements.append(args[2])
        event.listen(self.engine, "before_cursor_execute", observe)
        try:
            self.assertEqual(effective_statuses(self.doc), {})
        finally:
            event.remove(self.engine, "before_cursor_execute", observe)
        self.assertEqual(statements, [])


if __name__ == "__main__":
    unittest.main()
