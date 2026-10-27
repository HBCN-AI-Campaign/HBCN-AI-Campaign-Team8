"""Payment-method scope and abstention tests; model doubles prove routing only."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from app.business_review.dataset import gold_snapshot
from app.business_review.decision import ModelCertificate, ModelJudgment, semantic_refs, supported_answer
from app.business_review.graph import run_review
from tests.test_business_review import fact, result, scope_fact


def payment_snapshot(terms="T/T"):
    snapshot=gold_snapshot("8")
    fact(snapshot,"CT1","payment_terms",terms)
    scope_fact(snapshot,"CT1",terms if isinstance(terms,str) and terms.strip() else "No payment terms")
    return snapshot


def add_order(snapshot,terms="T/T",contract=None):
    ct=next(d for d in snapshot.documents if d.doc_code=="CT1")
    order=ct.model_copy(deep=True);order.doc_code="O1";order.type_code="COMMERCIAL_ORDER"
    snapshot.documents.append(order)
    for key,value in deepcopy(order.fields).items():fact(snapshot,"O1",key,value)
    fact(snapshot,"O1","payment_terms",terms)
    scope_fact(snapshot,"O1",terms if isinstance(terms,str) and terms.strip() else "No payment terms")
    if contract is not None:fact(snapshot,"O1","contract_no",contract)
    return order


class PaymentMethodRulesTests(unittest.TestCase):
    def test_exact_allowed_methods_use_contract_and_do_not_require_payment_order_method(self):
        for terms in ("T/T"," ＴＴ ","转账","银行转账","现金","CASH","Bank Transfer","Telegraphic Transfer"):
            with self.subTest(terms=terms):
                snapshot=payment_snapshot(terms)
                snapshot.documents=[d for d in snapshot.documents if d.type_code!="PAYMENT_INSTRUCTION"]
                finding=result(snapshot,"T13")
                self.assertEqual((finding.status,finding.route),("pass","none"))
                self.assertEqual({e.ref for e in finding.evidence},{"CT1.contract_no","CT1.payment_terms","CT1.trade_terms_scope"})

    def test_explicit_other_method_is_a_strong_difference(self):
        for terms in ("L/C","信用证","Letter of Credit","D/P","D/A","承兑汇票"):
            with self.subTest(terms=terms):
                finding=result(payment_snapshot(terms),"T13")
                self.assertEqual((finding.status,finding.lane,finding.route),("fail","rule","none"))

    def test_negation_options_and_conditions_are_never_substring_passes(self):
        for terms in ("No T/T","不得使用转账","T/T or L/C","30% T/T, balance L/C","T/T after shipment",
                      "CFR BAYUQUAN, CHINA","N/A","协商支付方式"):
            with self.subTest(terms=terms):
                snapshot=payment_snapshot(terms)
                finding=result(snapshot,"T13")
                self.assertEqual((finding.status,finding.route),("pending","semantic"))
                self.assertEqual(semantic_refs(snapshot,"T13"),{"CT1.contract_no","CT1.payment_terms","CT1.trade_terms_scope"})

    def test_unparsed_absence_is_pending_but_verified_absence_is_not_applicable(self):
        snapshot=payment_snapshot(None)
        self.assertEqual((result(snapshot,"T13").status,result(snapshot,"T13").route),("pending","facts"))
        fact(snapshot,"CT1","payment_terms_absence_checked",True)
        self.assertEqual(result(snapshot,"T13").status,"not_applicable")
        self.assertEqual(semantic_refs(snapshot,"T13"),{"CT1.contract_no","CT1.payment_terms_absence_checked","CT1.trade_terms_scope"})

    def test_absence_marker_requires_true_and_current_evidence(self):
        snapshot=payment_snapshot(None);fact(snapshot,"CT1","optional_fields_checked",True)
        self.assertEqual(result(snapshot,"T13").route,"facts")
        self.assertIsNone(semantic_refs(snapshot,"T13"))
        for flag in (False,0,1,"true"):
            with self.subTest(flag=flag):
                snapshot=payment_snapshot(None);fact(snapshot,"CT1","payment_terms_absence_checked",flag)
                self.assertEqual(result(snapshot,"T13").status,"pending")
                self.assertIsNone(semantic_refs(snapshot,"T13"))
        snapshot=payment_snapshot(None);fact(snapshot,"CT1","payment_terms_absence_checked",True)
        next(d for d in snapshot.documents if d.doc_code=="CT1").sources["payment_terms_absence_checked"].verification="unknown"
        self.assertEqual(result(snapshot,"T13").status,"pending")
        self.assertIsNone(semantic_refs(snapshot,"T13"))
        evidence=next(d for d in snapshot.documents if d.doc_code=="CT1").sources["payment_terms_absence_checked"]
        evidence.verification="ocr";evidence.confidence=.99
        self.assertEqual(result(snapshot,"T13").route,"facts")
        self.assertIsNone(semantic_refs(snapshot,"T13"))

    def test_invalid_or_low_quality_terms_cannot_route_to_a_model(self):
        for value in (True,100,["T/T"],{"method":"T/T"}," "):
            with self.subTest(value=value):
                snapshot=payment_snapshot(value)
                self.assertEqual((result(snapshot,"T13").status,result(snapshot,"T13").route),("pending","facts"))
                self.assertIsNone(semantic_refs(snapshot,"T13"))
        for change in ("unknown","stale","low_confidence"):
            with self.subTest(change=change):
                snapshot=payment_snapshot("T/T after shipment")
                ct=next(d for d in snapshot.documents if d.doc_code=="CT1")
                if change=="unknown":ct.sources["payment_terms"].verification="unknown"
                elif change=="stale":ct.fields["payment_terms"]="T/T"
                else:ct.sources["payment_terms"].verification="ocr";ct.sources["payment_terms"].confidence=.89
                self.assertEqual(result(snapshot,"T13").route,"facts")
                self.assertIsNone(semantic_refs(snapshot,"T13"))

    def test_every_provided_order_is_checked(self):
        snapshot=payment_snapshot();add_order(snapshot,"L/C")
        self.assertEqual(result(snapshot,"T13").status,"fail")
        fact(snapshot,"O1","payment_terms","转账")
        scope_fact(snapshot,"O1","转账")
        self.assertEqual(result(snapshot,"T13").status,"pass")
        fact(snapshot,"O1","payment_terms",None)
        self.assertEqual((result(snapshot,"T13").status,result(snapshot,"T13").route),("pending","facts"))
        self.assertIsNone(semantic_refs(snapshot,"T13"))
        fact(snapshot,"O1","payment_terms_absence_checked",True)
        self.assertEqual(result(snapshot,"T13").status,"pass")

    def test_unlinked_order_does_not_cause_a_difference_or_model_adjudication(self):
        snapshot=payment_snapshot();add_order(snapshot,"L/C",contract="OTHER-CONTRACT")
        self.assertEqual((result(snapshot,"T13").status,result(snapshot,"T13").route),("pending","facts"))
        self.assertIsNone(semantic_refs(snapshot,"T13"))

    def test_verified_contract_difference_survives_an_unresolved_additional_order(self):
        snapshot=payment_snapshot("L/C");add_order(snapshot,None)
        finding=result(snapshot,"T13")
        self.assertEqual(finding.status,"fail");self.assertIn("O1.payment_terms_absence_checked",finding.reason)

    def test_model_context_includes_each_order_and_its_confirmed_absence(self):
        snapshot=payment_snapshot("T/T after shipment");add_order(snapshot,None)
        fact(snapshot,"O1","payment_terms_absence_checked",True)
        finding=result(snapshot,"T13");refs=semantic_refs(snapshot,"T13")
        self.assertEqual(finding.route,"semantic")
        self.assertEqual(refs,{"CT1.contract_no","CT1.payment_terms","O1.contract_no","O1.payment_terms_absence_checked","CT1.trade_terms_scope","O1.trade_terms_scope"})
        self.assertTrue(supported_answer(snapshot,finding,list(refs)))
        self.assertFalse(supported_answer(snapshot,finding,list(refs-{"O1.payment_terms_absence_checked"})))

    def test_ambiguous_or_unverified_contract_scope_abstains(self):
        snapshot=payment_snapshot()
        ct=next(d for d in snapshot.documents if d.doc_code=="CT1")
        ct.sources["contract_no"].verification="unknown"
        self.assertEqual(result(snapshot,"T13").route,"facts")
        self.assertIsNone(semantic_refs(snapshot,"T13"))
        snapshot=payment_snapshot();ct=next(d for d in snapshot.documents if d.doc_code=="CT1")
        duplicate=ct.model_copy(deep=True);duplicate.doc_code="CT2";snapshot.documents.append(duplicate)
        self.assertEqual(result(snapshot,"T13").route,"facts")
        self.assertIsNone(semantic_refs(snapshot,"T13"))


class PaymentMethodRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_conditional_clause_escalates_below_threshold_with_complete_source_refs(self):
        snapshot=payment_snapshot("T/T after shipment")
        # Synthetic certificate and answers exercise branches, not calibration quality.
        certificate=ModelCertificate(model_version="routing-test",calibration_report="synthetic-test",
            evaluation_report="synthetic-test",approved_rule_ids={"T13"},accepted_precision=.95,
            independent_sample_families=5,business_approved=True)
        answer=ModelJudgment(status="pass",reason="Synthetic conditional-clause interpretation",
            evidence_refs=sorted(semantic_refs(snapshot,"T13")),model_version="routing-test",probability=.8999)
        decision=SimpleNamespace(certificate=certificate,judge=AsyncMock(return_value=answer))
        language=SimpleNamespace(judge=AsyncMock(return_value=answer))
        report=await run_review(snapshot,decision=decision,llm=language)
        finding=next(f for f in report.findings if f.rule_id=="T13")
        self.assertEqual((finding.status,finding.lane),("pass","llm"))
        self.assertIn("T13",{call.args[1].rule_id for call in decision.judge.await_args_list})
        self.assertIn("T13",{call.args[1].rule_id for call in language.judge.await_args_list})
        self.assertEqual(next(f for f in report.findings if f.rule_id=="B01").status,"fail")

    async def test_strong_difference_and_missing_facts_do_not_reach_models(self):
        for terms,status in (("L/C","fail"),(None,"pending")):
            with self.subTest(terms=terms):
                decision=SimpleNamespace(certificate=None,judge=AsyncMock(return_value=None))
                language=SimpleNamespace(judge=AsyncMock(return_value=None))
                report=await run_review(payment_snapshot(terms),decision=decision,llm=language)
                self.assertEqual(next(f for f in report.findings if f.rule_id=="T13").status,status)
                self.assertNotIn("T13",{call.args[1].rule_id for call in decision.judge.await_args_list})
                self.assertNotIn("T13",{call.args[1].rule_id for call in language.judge.await_args_list})
