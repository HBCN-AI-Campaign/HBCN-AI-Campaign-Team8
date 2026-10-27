from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from app.business_review.contracts import Evidence, FacilityAssessment
from app.business_review.dataset import gold_snapshot
from app.business_review.decision import ModelCertificate, ModelJudgment, semantic_refs, supported_answer
from app.business_review.graph import run_review
from app.business_review.rules import account_number, evaluate
from tests.test_business_review import fact, result, scope_fact


def payee_snapshot():
    snapshot=gold_snapshot("8")
    scope_fact(snapshot,"CT1")
    for code in ("CT1","PI1"):
        fact(snapshot,code,"payee_account","001234AB90")
        fact(snapshot,code,"payee_bank","EXAMPLE BANK SHANGHAI")
    return snapshot


class BeneficiaryRulesTests(unittest.TestCase):
    def test_account_formatting_preserves_letters_and_leading_zeroes(self):
        self.assertEqual(account_number("００１２３４-ab90"),"001234AB90")
        self.assertNotEqual(account_number("001234AB90"),account_number("1234AB90"))
        self.assertNotEqual(account_number("001234AB90"),account_number("001234AC90"))
        for value in (1234,True,None,"1234/5678","账号1234"):
            with self.subTest(value=value),self.assertRaises(ValueError):account_number(value)

    def test_verified_details_match_and_cite_trade_party_and_both_sides(self):
        finding=result(payee_snapshot(),"T12")
        self.assertEqual(finding.status,"pass")
        self.assertTrue({"CT1.contract_no","IV1.contract_no","CT1.seller","IV1.seller","PI1.payee",
                         "CT1.payee_account","PI1.payee_account","CT1.payee_bank","PI1.payee_bank"}<=
                        {e.ref for e in finding.evidence})

    def test_definite_account_difference_is_not_hidden_by_missing_bank(self):
        for account in ("1234AB90","001234AC90"):
            with self.subTest(account=account):
                snapshot=payee_snapshot();fact(snapshot,"PI1","payee_account",account)
                fact(snapshot,"CT1","payee_bank",None)
                finding=result(snapshot,"T12")
                self.assertEqual((finding.status,finding.route),("fail","none"))
                self.assertIn("未核实",finding.reason)

    def test_invalid_or_unverified_accounts_are_not_definite_differences(self):
        for value in (1234,"1234/5678"):
            with self.subTest(value=value):
                snapshot=payee_snapshot();fact(snapshot,"PI1","payee_account",value)
                finding=result(snapshot,"T12")
                self.assertEqual((finding.status,finding.route),("pending","facts"))
        snapshot=payee_snapshot()
        next(d for d in snapshot.documents if d.doc_code=="PI1").sources["payee_account"].verification="unknown"
        self.assertEqual(result(snapshot,"T12").status,"pending")

    def test_bank_name_difference_is_semantic_and_requires_complete_context(self):
        snapshot=payee_snapshot();fact(snapshot,"PI1","payee_bank","示例银行上海分行")
        finding=result(snapshot,"T12")
        self.assertEqual((finding.status,finding.route),("pending","semantic"))
        refs=semantic_refs(snapshot,"T12")
        self.assertTrue(supported_answer(snapshot,finding,list(refs)))
        self.assertFalse(supported_answer(snapshot,finding,list(refs-{"IV1.contract_no"})))

    def test_only_written_details_are_compared_after_explicit_absence_check(self):
        snapshot=payee_snapshot();fact(snapshot,"CT1","payee_bank",None)
        fact(snapshot,"CT1","optional_fields_checked",True)
        fact(snapshot,"PI1","payee_bank",None)
        self.assertEqual(result(snapshot,"T12").status,"pass")
        for flag in (False,1,"true"):
            with self.subTest(flag=flag):
                fact(snapshot,"CT1","optional_fields_checked",flag)
                self.assertEqual((result(snapshot,"T12").status,result(snapshot,"T12").route),("pending","facts"))

    def test_confirmed_absence_is_not_applicable_but_missing_extraction_is_pending(self):
        snapshot=gold_snapshot("8")
        self.assertEqual(result(snapshot,"T12").status,"pending")
        scope_fact(snapshot,"CT1")
        fact(snapshot,"CT1","optional_fields_checked",True)
        self.assertEqual(result(snapshot,"T12").status,"not_applicable")

    def test_known_difference_survives_an_unresolved_additional_payment(self):
        snapshot=payee_snapshot()
        pay=next(d for d in snapshot.documents if d.doc_code=="PI1")
        extra=pay.model_copy(deep=True);extra.doc_code="PI2";snapshot.documents.append(extra)
        for key,value in deepcopy(extra.fields).items():fact(snapshot,"PI2",key,value)
        fact(snapshot,"PI2","payee","UNMATCHED SELLER")
        fact(snapshot,"PI1","payee_account","001234AC90")
        self.assertEqual(result(snapshot,"T12").status,"fail")
        fact(snapshot,"PI1","payee_account","001234AB90")
        finding=result(snapshot,"T12")
        self.assertEqual((finding.status,finding.route),("pending","facts"))

    def test_order_details_must_be_checked_and_unlinked_order_is_not_compared(self):
        snapshot=payee_snapshot()
        order=snapshot.documents[0].model_copy(deep=True);order.doc_code="O1";order.type_code="COMMERCIAL_ORDER"
        snapshot.documents.append(order)
        for key,value in deepcopy(order.fields).items():fact(snapshot,"O1",key,value)
        fact(snapshot,"O1","payee_account","001234AC90");fact(snapshot,"O1","payee_bank","OTHER BANK")
        self.assertEqual(result(snapshot,"T12").status,"fail")
        fact(snapshot,"O1","payee_account","001234AB90")
        finding=result(snapshot,"T12");refs=semantic_refs(snapshot,"T12")
        self.assertEqual(finding.route,"semantic")
        self.assertIn("O1.payee_bank",refs)
        self.assertFalse(supported_answer(snapshot,finding,list(refs-{"O1.payee_bank"})))
        fact(snapshot,"O1","contract_no","UNRELATED-CONTRACT")
        self.assertEqual((result(snapshot,"T12").status,result(snapshot,"T12").route),("pending","facts"))

    def test_different_invoice_or_party_blocks_unrelated_account_comparison(self):
        for code,key,value in (("IV1","contract_no","OTHER-CONTRACT"),("IV1","seller","OTHER SELLER"),("PI1","payee","OTHER SELLER")):
            with self.subTest(code=code,key=key):
                snapshot=payee_snapshot();fact(snapshot,"PI1","payee_account","001234AC90")
                fact(snapshot,code,key,value)
                self.assertEqual((result(snapshot,"T12").status,result(snapshot,"T12").route),("pending","facts"))

    def test_conditional_bank_context_does_not_demand_unwritten_account(self):
        snapshot=payee_snapshot();fact(snapshot,"CT1","payee_account",None)
        fact(snapshot,"CT1","optional_fields_checked",True)
        fact(snapshot,"PI1","payee_bank","示例银行")
        finding=result(snapshot,"T12");refs=semantic_refs(snapshot,"T12")
        self.assertEqual(finding.route,"semantic")
        self.assertIn("CT1.optional_fields_checked",refs)
        self.assertNotIn("CT1.payee_account",refs)
        self.assertTrue(supported_answer(snapshot,finding,list(refs)))


def facility_snapshot():
    snapshot=gold_snapshot("8")
    for code in ("F1","D1"):
        for key,value in {"borrower":"EXAMPLE BORROWER","facility":"Revolving Loan","tranche":"R1"}.items():fact(snapshot,code,key,value)
    for key,value in {"allowed_currencies":["CNY"],"interest_periods":["1个月"],"disbursement_threshold":"100000",
                      "disbursement_threshold_currency":"CNY"}.items():fact(snapshot,"F1",key,value)
    for key,value in {"interest_period":"1个月","disbursement_method":"银行受托支付"}.items():fact(snapshot,"D1",key,value)
    return snapshot


class FacilityScopeRulesTests(unittest.TestCase):
    def test_valid_corresponding_facility_supplies_conditions(self):
        snapshot=facility_snapshot()
        for rule_id in ("A07","A09","A14"):
            self.assertEqual(result(snapshot,rule_id).status,"pass")
        fact(snapshot,"F1","allowed_currencies",["USD"])
        self.assertEqual(result(snapshot,"A07").status,"fail")

    def test_other_borrower_facility_or_tranche_cannot_supply_conditions(self):
        for key,value in (("borrower","OTHER BORROWER"),("facility","Acceptance"),("tranche","R2")):
            with self.subTest(key=key):
                snapshot=facility_snapshot();fact(snapshot,"F1",key,value)
                for rule_id in ("A07","A09","A14"):
                    finding=result(snapshot,rule_id)
                    self.assertEqual((finding.status,finding.route),("pending","facts"))

    def test_unknown_scope_and_unresolved_structured_context_block_flat_conditions(self):
        snapshot=facility_snapshot()
        next(d for d in snapshot.documents if d.doc_code=="F1").sources["facility"].verification="unknown"
        for rule_id in ("A07","A09","A14"):self.assertEqual(result(snapshot,rule_id).status,"pending")
        snapshot=facility_snapshot();snapshot.facility_assessment=FacilityAssessment(issues=["多个主体未对应"])
        for rule_id in ("A07","A09","A14"):self.assertEqual(result(snapshot,rule_id).status,"pending")

    def test_optional_skip_requires_boolean_true_with_verified_source(self):
        for flag in (False,0,1,"true",None):
            with self.subTest(flag=flag):
                snapshot=gold_snapshot("8");fact(snapshot,"D1","optional_fields_checked",flag)
                for rule_id in ("A05","A09"):self.assertEqual(result(snapshot,rule_id).status,"pending")
        snapshot=gold_snapshot("8");fact(snapshot,"D1","optional_fields_checked",True)
        for rule_id in ("A05","A09"):self.assertEqual(result(snapshot,rule_id).status,"not_applicable")
        next(d for d in snapshot.documents if d.doc_code=="D1").sources["optional_fields_checked"].verification="unknown"
        for rule_id in ("A05","A09"):self.assertEqual(result(snapshot,rule_id).status,"pending")

    def test_empty_tranche_needs_explicit_original_check_before_using_conditions(self):
        snapshot=facility_snapshot();fact(snapshot,"D1","tranche",None)
        for rule_id in ("A07","A09","A14"):self.assertEqual(result(snapshot,rule_id).status,"pending")
        fact(snapshot,"D1","optional_fields_checked",True)
        for rule_id in ("A07","A09","A14"):self.assertEqual(result(snapshot,rule_id).status,"pass")


class BeneficiaryRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_low_confidence_bank_interpretation_upgrades_to_language_with_complete_refs(self):
        snapshot=payee_snapshot();fact(snapshot,"PI1","payee_bank","示例银行")
        refs=sorted(semantic_refs(snapshot,"T12"))
        # Synthetic certificate/output exercise routing only, never model quality.
        certificate=ModelCertificate(model_version="routing-test",calibration_report="synthetic-test",
            evaluation_report="synthetic-test",approved_rule_ids={"T12"},accepted_precision=.95,
            independent_sample_families=5,business_approved=True)
        answer=ModelJudgment(status="pass",reason="synthetic bank-name interpretation",evidence_refs=refs,
            model_version="routing-test",probability=.8999)
        decision=SimpleNamespace(certificate=certificate,judge=AsyncMock(return_value=answer))
        language=SimpleNamespace(judge=AsyncMock(return_value=answer))
        report=await run_review(snapshot,decision=decision,llm=language)
        finding=next(f for f in report.findings if f.rule_id=="T12")
        self.assertEqual((finding.status,finding.lane),("pass","llm"))
        self.assertEqual(decision.judge.await_count,1);self.assertEqual(language.judge.await_count,1)
        self.assertEqual(next(f for f in report.findings if f.rule_id=="B01").status,"fail")

    async def test_account_difference_never_reaches_models(self):
        snapshot=payee_snapshot();fact(snapshot,"PI1","payee_account","001234AC90")
        decision=SimpleNamespace(certificate=None,judge=AsyncMock(return_value=None))
        language=SimpleNamespace(judge=AsyncMock(return_value=None))
        report=await run_review(snapshot,decision=decision,llm=language)
        self.assertEqual(next(f for f in report.findings if f.rule_id=="T12").status,"fail")
        decision.judge.assert_not_awaited();language.judge.assert_not_awaited()
