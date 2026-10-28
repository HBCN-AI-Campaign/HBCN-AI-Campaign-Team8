"""Focused deterministic checks for business-rule boundaries."""
import unittest

from app.business_review.service import _finding
from app.rule_engine.base import DocBundle, Status
from app.rule_engine.rules import (R_SupportingAmountChain, R_SupportingBuyer, R_SupportingContractNo,
                                   R_SupportingPaymentMethod)


class SupportingRuleTests(unittest.TestCase):
    def test_customs_protocol_can_match_invoice_number_but_wrong_waybill_contract_fails(self):
        documents = DocBundle(by_type={
            "COMMERCIAL_CONTRACT": [{"contract_no": "CT-1"}],
            "PROFORMA_INVOICE": [{"contract_no": "CT-1", "invoice_no": "IV-1"}],
            "CUSTOMS_DECLARATION": [{"contract_no": "IV-1"}],
        })
        self.assertEqual(R_SupportingContractNo().evaluate(documents).status, Status.PASS)

        documents.by_type["WAYBILL"] = [{"contract_no": "CT-OTHER"}]
        self.assertEqual(R_SupportingContractNo().evaluate(documents).status, Status.FAIL)

    def test_invoice_above_contract_is_a_hard_failure(self):
        documents = DocBundle(by_type={
            "COMMERCIAL_CONTRACT": [{"amount": 100}],
            "PROFORMA_INVOICE": [{"amount": 101}],
        })
        self.assertEqual(R_SupportingAmountChain().evaluate(documents).status, Status.FAIL)

    def test_missing_payment_instruction_cannot_pass_on_upstream_amounts(self):
        documents = DocBundle(by_type={
            "COMMERCIAL_CONTRACT": [{"amount": 100}],
            "COMMERCIAL_ORDER": [{"amount": 95}],
            "PROFORMA_INVOICE": [{"amount": 90}],
        })
        result = R_SupportingAmountChain().evaluate(documents)
        finding = _finding(result)

        self.assertEqual(result.status, Status.WARN)
        self.assertIn("缺少必需支付指令", result.why)
        self.assertEqual(finding["status"], "needs_review")
        self.assertTrue(finding["requires_resolution"])

    def test_complete_amount_chain_with_payment_instruction_can_pass(self):
        documents = DocBundle(by_type={
            "COMMERCIAL_CONTRACT": [{"amount": 100}],
            "COMMERCIAL_ORDER": [{"amount": 95}],
            "PROFORMA_INVOICE": [{"amount": 90}],
            "PAYMENT_INSTRUCTION": [{"amount": 80}],
        })
        self.assertEqual(R_SupportingAmountChain().evaluate(documents).status, Status.PASS)

    def test_rule_evidence_requires_both_page_and_bbox(self):
        for source in (
            {"bbox": [0.1, 0.1, 0.2, 0.2]},
            {"page": 1},
            {"page": 1, "bbox": [0.2, 0.2, 0.1, 0.3]},
        ):
            with self.subTest(source=source):
                documents = DocBundle(by_type={}, meta_by_type={
                    "COMMERCIAL_CONTRACT": [{
                        "field_sources": {"amount": source},
                    }],
                })
                self.assertIsNone(documents.locate("COMMERCIAL_CONTRACT", "amount"))

    def test_buyer_borrower_source_conflict_is_routed_to_human_review(self):
        documents = DocBundle(by_type={
            "FACILITY_LETTER": [{"borrower": "Borrower Ltd"}],
            "COMMERCIAL_CONTRACT": [{"buyer": "Buyer Ltd"}],
            "PROFORMA_INVOICE": [{"buyer": "Buyer Ltd"}],
        }, meta_by_type={
            "FACILITY_LETTER": [{"doc_id": 11, "field_sources": {"borrower": {"page": 1, "bbox": [0.1, 0.1, 0.2, 0.2]}}}],
            "COMMERCIAL_CONTRACT": [{"doc_id": 12, "field_sources": {"buyer": {"page": 2, "bbox": [0.2, 0.2, 0.3, 0.3]}}}],
            "PROFORMA_INVOICE": [{"doc_id": 13, "field_sources": {"buyer": {"page": 3, "bbox": [0.3, 0.3, 0.4, 0.4]}}}],
        })
        finding = _finding(R_SupportingBuyer().evaluate(documents))
        self.assertEqual(finding["status"], "needs_review")
        self.assertTrue(finding["requires_resolution"])
        self.assertEqual(finding["business_conflict"], "BUYER_BORROWER_RULE_CONFLICT")
        self.assertEqual(finding["evidence"][0][3]["doc_id"], 11)


class PaymentMethodFieldKeyTests(unittest.TestCase):
    """② 修复：支付方式规则读注册表规范 key `payment_terms`（旧 `payment_method` 不存在）。

    依据：解析注册表 COMMERCIAL_CONTRACT/PROFORMA 已注册 `payment_terms`；企业版 T13 同读
    `payment_terms`（见 docs/business/history/.../业务审核实施规划.md:119）。
    """

    def test_contract_payment_terms_allows_pass(self):
        docs = DocBundle(by_type={"COMMERCIAL_CONTRACT": [{"payment_terms": "转账"}]})
        self.assertEqual(R_SupportingPaymentMethod().evaluate(docs).status, Status.PASS)

    def test_order_payment_terms_is_used_when_contract_absent(self):
        docs = DocBundle(by_type={"COMMERCIAL_ORDER": [{"payment_terms": "T/T"}]})
        self.assertEqual(R_SupportingPaymentMethod().evaluate(docs).status, Status.PASS)

    def test_non_allowed_terms_warn(self):
        docs = DocBundle(by_type={"COMMERCIAL_CONTRACT": [{"payment_terms": "L/C"}]})
        self.assertEqual(R_SupportingPaymentMethod().evaluate(docs).status, Status.WARN)

    def test_legacy_payment_method_key_is_no_longer_read(self):
        # 旧键恒 SKIP 的缺陷必须已修：只给 payment_method 时不再被读（结果仍是 SKIP 没读到值）
        docs = DocBundle(by_type={"COMMERCIAL_CONTRACT": [{"payment_method": "转账"}]})
        got = R_SupportingPaymentMethod().evaluate(docs)
        self.assertEqual(got.status, Status.SKIP)
        self.assertIn("未明确支付方式", got.why)


if __name__ == "__main__":
    unittest.main()
