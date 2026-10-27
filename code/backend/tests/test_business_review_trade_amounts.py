"""Transaction amount checks use independent facts, never inferred allocations."""
import unittest

from app.business_review.dataset import gold_snapshot
from app.business_review.rules import evaluate
from tests.test_business_review import fact


class TradeAmountTests(unittest.TestCase):
    def snapshot(self):
        s = gold_snapshot("8")
        for code, values in {
            "CT1": {"amount": "1000.00", "currency": "CNY", "seller": "Supplier A"},
            "IV1": {"amount": "800.00", "currency": "CNY", "seller": "Supplier A"},
            "PI1": {"amount": "700.00", "currency": "CNY", "payee": "Supplier A"},
            "CD1": {"amount": "900.00", "currency": "CNY"},
        }.items():
            for key, value in values.items():
                fact(s, code, key, value)
        return s

    def findings(self, s):
        return {f.id: f for f in evaluate(s) if f.rule_id == "T08"}

    def test_contract_overrun_is_visible_when_payment_amount_is_unverified(self):
        s = self.snapshot()
        fact(s, "CT1", "amount", "799.99")
        fact(s, "PI1", "amount", "700", verification="unknown")
        findings = self.findings(s)
        self.assertEqual(findings["T08"].status, "fail")
        self.assertEqual(findings["T08:payment"].status, "pending")
        self.assertNotIn("PI1.amount", {e.ref for e in findings["T08"].evidence})

    def test_contract_comparison_does_not_invent_a_multiple_payment_allocation(self):
        s = self.snapshot()
        second = next(d for d in s.documents if d.doc_code == "PI1").model_copy(deep=True)
        second.doc_code = "PI2"
        for evidence in second.sources.values():
            evidence.doc_code = "PI2"
            evidence.ref = f"PI2.{evidence.field}"
        s.documents.append(second)
        findings = self.findings(s)
        self.assertEqual(findings["T08"].status, "pass")
        self.assertEqual(findings["T08:payment"].status, "pending")
        self.assertEqual(findings["T08:CD1"].status, "pending")

    def test_missing_payment_does_not_hide_contract_invoice_result(self):
        s = self.snapshot()
        s.documents = [d for d in s.documents if d.doc_code != "PI1"]
        findings = self.findings(s)
        self.assertEqual(findings["T08"].status, "pass")
        self.assertEqual(findings["T08:payment"].status, "pending")

    def test_other_payee_cannot_pass_support_amount(self):
        s = self.snapshot()
        fact(s, "PI1", "payee", "Supplier B")
        findings = self.findings(s)
        self.assertEqual(findings["T08"].status, "pass")
        for key in ("T08:payment", "T08:CD1"):
            self.assertEqual((findings[key].status, findings[key].route), ("pending", "facts"))
            self.assertIn("收款人", findings[key].reason)

    def test_support_seller_mismatch_or_unverified_seller_requires_resolution(self):
        for value, verification in (("Supplier B", "gold_manual"), ("Supplier A", "unknown")):
            with self.subTest(value=value, verification=verification):
                s = self.snapshot()
                fact(s, "CD1", "seller", value, verification)
                f = self.findings(s)["T08:CD1"]
                self.assertEqual(f.status, "pending")

    def test_verified_support_comparison_cites_parties_and_linkage(self):
        f = self.findings(self.snapshot())["T08:CD1"]
        self.assertEqual(f.status, "pass")
        self.assertTrue({"CT1.contract_no", "IV1.contract_no", "CD1.contract_no",
                         "CT1.seller", "IV1.seller", "PI1.payee", "PI1.amount", "CD1.amount"}
                        .issubset({e.ref for e in f.evidence}))

    def test_invalid_currency_never_reaches_amount_pass(self):
        for value in ("", "人民币", ["CNY"], True):
            with self.subTest(value=value):
                s = self.snapshot()
                fact(s, "CT1", "currency", value)
                findings = self.findings(s)
                self.assertEqual(findings["T08"].status, "pending")
                self.assertEqual(findings["T08:payment"].status, "pending")
                self.assertEqual(findings["T08:CD1"].status, "pending")

    def test_payment_and_support_overrun_remain_separate_differences(self):
        s = self.snapshot()
        fact(s, "PI1", "amount", "900.01")
        findings = self.findings(s)
        self.assertEqual(findings["T08"].status, "pass")
        self.assertEqual(findings["T08:payment"].status, "fail")
        self.assertEqual(findings["T08:CD1"].status, "fail")

    def test_unverified_contract_total_does_not_hide_payment_over_invoice(self):
        s = self.snapshot()
        fact(s, "CT1", "amount", "1000", verification="unknown")
        fact(s, "PI1", "amount", "800.01")
        findings = self.findings(s)
        self.assertEqual(findings["T08"].status, "pending")
        self.assertEqual(findings["T08:payment"].status, "fail")
        self.assertNotIn("CT1.amount", {e.ref for e in findings["T08:payment"].evidence})

    def test_cross_currency_or_uncertain_party_does_not_create_definite_difference(self):
        for key, value, verification in (("currency", "USD", "gold_manual"),
                                         ("seller", "Supplier A", "unknown")):
            with self.subTest(key=key):
                s = self.snapshot()
                fact(s, "CT1", key, value, verification)
                fact(s, "PI1", "amount", "1001.00")
                findings = self.findings(s)
                for item in ("T08", "T08:payment", "T08:CD1"):
                    self.assertEqual((findings[item].status, findings[item].route), ("pending", "facts"))


if __name__ == "__main__":
    unittest.main()
