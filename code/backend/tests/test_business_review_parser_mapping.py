"""Business-source label mapping regressions through the real parser gate."""
import unittest

from app.parsing.pipeline import resolve, validate_candidate
from app.parsing.registry import FIELDS
from tests.test_parsing import page


class BusinessPaymentClauseMappingTests(unittest.TestCase):
    def spec(self,kind="COMMERCIAL_CONTRACT"):
        return next(f for f in FIELDS[kind] if f["key"]=="payment_terms")

    def candidate(self,raw,value):
        return dict(key="payment_terms",value=value,raw_value=raw,block_ids=["p1b0"],visual_state="clear")

    def test_registered_label_can_be_removed_but_the_entire_clause_must_match(self):
        for kind in ("COMMERCIAL_CONTRACT","PROFORMA_INVOICE"):
            for label in ("Payment","Payment Terms","Terms of Payment","付款条款"):
                with self.subTest(kind=kind,label=label):
                    spec=self.spec(kind);raw=label+": O/A 90 days from B/L date"
                    checked=validate_candidate(self.candidate(raw,"O/A 90 days from B/L date"),spec,[page(text=raw)],"vision")
                    self.assertEqual(checked["issues"],[])
                    self.assertEqual(resolve(spec,[checked])["value"],"O/A 90 days from B/L date")

    def test_alias_does_not_erase_conditions_or_accept_a_different_clause(self):
        spec=self.spec();raw="Payment: O/A 90 days from B/L date, subject to written agreement"
        for value in ("O/A 90 days from B/L date","T/T","CFR BAYUQUAN"):
            checked=validate_candidate(self.candidate(raw,value),spec,[page(text=raw)],"vision")
            self.assertIn("VALUE_SOURCE_MISMATCH",checked["issues"])
            self.assertIsNone(resolve(spec,[checked])["value"])

    def test_similar_unregistered_label_is_not_stripped(self):
        spec=self.spec();raw="Prepayment: O/A 90 days from B/L date"
        checked=validate_candidate(self.candidate(raw,"O/A 90 days from B/L date"),spec,[page(text=raw)],"vision")
        self.assertIn("VALUE_SOURCE_MISMATCH",checked["issues"])

    def test_source_membership_is_still_required(self):
        spec=self.spec();raw="Payment: O/A 90 days from B/L date"
        checked=validate_candidate(self.candidate(raw,"O/A 90 days from B/L date"),spec,[page(text="Payment: T/T")],"vision")
        self.assertIn("RAW_VALUE_NOT_GROUNDED",checked["issues"])
        self.assertIsNone(resolve(spec,[checked])["value"])
