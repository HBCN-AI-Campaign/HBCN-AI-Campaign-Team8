"""Date boundary and complete-evidence tests; no model quality is inferred."""
from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from app.business_review.dataset import gold_snapshot
from app.business_review.decision import ModelJudgment, semantic_refs
from app.business_review.graph import run_review
from app.business_review.rules import evaluate, iso_date
from tests.test_business_review import fact, scope_fact


def timing_snapshot(terms=None):
    snapshot=gold_snapshot("8")
    ct=next(d for d in snapshot.documents if d.doc_code=="CT1")
    fields={
        "CT1":{"date":"2026-01-01","payment_terms":terms},
        "IV1":{"date":"2026-01-31","payment_terms":terms},
        "BL1":{"contract_no":ct.fields["contract_no"],"buyer":ct.fields["buyer"],"seller":ct.fields["seller"],"shipment_date":"2026-01-20"},
        "CD1":{"date":"2026-01-21"},
        "PI1":{"payment_date":"2026-04-30"},
        "D1":{"borrower":ct.fields["buyer"],"date":"2026-04-29","drawdown_date":"2026-04-30"},
    }
    for code,items in fields.items():
        for key,value in items.items():fact(snapshot,code,key,value)
    if terms is None:
        for code in ("CT1","IV1"):fact(snapshot,code,"payment_terms_absence_checked",True)
    for code in ("CT1","IV1"):scope_fact(snapshot,code,terms or "No payment terms")
    return snapshot


def finding(snapshot,id="T04"):
    return next(f for f in evaluate(snapshot) if f.id==id)


def copy_invoice(snapshot,code="IV2",when="2026-01-15"):
    source=next(d for d in snapshot.documents if d.doc_code=="IV1")
    target=source.model_copy(deep=True);target.doc_code=code;snapshot.documents.append(target)
    for key,value in target.fields.copy().items():fact(snapshot,code,key,value)
    fact(snapshot,code,"date",when)
    return target


class TradeDateRulesTests(unittest.TestCase):
    def test_contract_dates_cover_every_provided_type_and_exclude_facility(self):
        s=timing_snapshot();fact(s,"F1","date","2030-01-01")
        parts=[f for f in evaluate(s) if f.id.startswith("T04:contract:")]
        self.assertEqual({f.id for f in parts},{"T04:contract:"+code for code in ("IV1","BL1","CD1","PI1","D1")})
        self.assertTrue(all(f.status=="pass" for f in parts))

    def test_contract_date_difference_survives_missing_terms(self):
        s=timing_snapshot();fact(s,"CT1","date","2026-02-01");fact(s,"CT1","payment_terms_absence_checked",False)
        self.assertEqual(finding(s).route,"facts")
        self.assertEqual(finding(s,"T04:contract:IV1").status,"fail")

    def test_contract_date_equality_is_allowed(self):
        s=timing_snapshot();fact(s,"IV1","date","2026-01-01")
        self.assertEqual(finding(s,"T04:contract:IV1").status,"pass")

    def test_default_is_three_calendar_months_with_month_end_clipping(self):
        s=timing_snapshot();f=finding(s)
        self.assertEqual(f.status,"pass");self.assertIn("2026-04-30",f.reason)
        fact(s,"D1","drawdown_date","2026-05-01")
        self.assertEqual(finding(s).status,"fail")

    def test_leap_year_and_ninety_days_are_not_calendar_months(self):
        s=timing_snapshot();fact(s,"IV1","date","2023-11-30");fact(s,"D1","drawdown_date","2024-02-29")
        self.assertEqual(finding(s).status,"pass");self.assertIn("2024-02-29",finding(s).reason)
        fact(s,"D1","drawdown_date","2024-03-01");self.assertEqual(finding(s).status,"fail")
        fact(s,"IV1","date","2026-02-01");fact(s,"D1","drawdown_date","2026-05-02")
        self.assertEqual(finding(s).status,"fail")  # 90 days, but past May 1.

    def test_earliest_of_all_related_invoices_controls_default(self):
        s=timing_snapshot();copy_invoice(s)
        self.assertEqual(finding(s).status,"fail");self.assertIn("2026-04-15",finding(s).reason)
        s.documents.reverse();self.assertIn("2026-04-15",finding(s).reason)

    def test_unrelated_or_unverified_invoice_cannot_change_default(self):
        for key,value in (("contract_no","OTHER"),("buyer","OTHER"),("seller","OTHER")):
            with self.subTest(key=key):
                s=timing_snapshot();copy_invoice(s);fact(s,"IV2",key,value)
                self.assertEqual((finding(s).status,finding(s).route),("pending","facts"))
        s=timing_snapshot();copy_invoice(s).sources["date"].verification="unknown"
        self.assertEqual(finding(s).route,"facts")

    def test_payment_and_drawdown_equality_allowed_but_next_day_fails(self):
        s=timing_snapshot();self.assertEqual(finding(s,"T04:payment:PI1").status,"pass")
        fact(s,"PI1","payment_date","2026-05-01")
        self.assertEqual(finding(s,"T04:payment:PI1").status,"fail")

    def test_payment_borrower_link_is_required_before_date_failure(self):
        s=timing_snapshot();fact(s,"PI1","payment_date","2030-01-01");fact(s,"PI1","remitter_name","another borrower")
        self.assertEqual((finding(s,"T04:payment:PI1").status,finding(s,"T04:payment:PI1").route),("pending","facts"))
        self.assertEqual(finding(s,"T04:contract:PI1").route,"facts")

    def test_missing_payment_has_an_explicit_pending_result(self):
        s=timing_snapshot();s.documents=[d for d in s.documents if d.doc_code!="PI1"]
        self.assertEqual(finding(s,"T04:payment:missing").route,"facts")
        self.assertIsNone(semantic_refs(s,"T04"))

    def test_same_borrower_but_another_payee_is_not_a_fixed_date_failure(self):
        s=timing_snapshot();fact(s,"PI1","payment_date","2030-01-01");fact(s,"PI1","payee","OTHER SELLER")
        self.assertEqual((finding(s,"T04:payment:PI1").status,finding(s,"T04:payment:PI1").route),("pending","facts"))

    def test_optional_transport_documents_can_be_absent(self):
        s=timing_snapshot("Pay after delivery")
        s.documents=[d for d in s.documents if d.doc_code not in {"BL1","CD1"}]
        self.assertEqual((finding(s).status,finding(s).route),("pending","semantic"))
        self.assertIsNotNone(semantic_refs(s,"T04"))
        self.assertFalse(any(f.id in {"T04:contract:BL1","T04:contract:CD1"} for f in evaluate(s)))

    def test_all_provided_dates_and_party_links_are_required_for_interpretation(self):
        for code,key in (("CT1","date"),("D1","date"),("D1","borrower"),("D1","drawdown_date"),
                         ("IV1","date"),("BL1","shipment_date"),("BL1","contract_no"),("CD1","date"),
                         ("PI1","payment_date"),("PI1","remitter_name"),("PI1","payee")):
            with self.subTest(code=code,key=key):
                s=timing_snapshot("T/T after shipment");fact(s,code,key,None)
                self.assertEqual(finding(s).route,"facts");self.assertIsNone(semantic_refs(s,"T04"))

    def test_missing_terms_are_not_absent_terms(self):
        for flag in (False,1,"true",None):
            s=timing_snapshot();fact(s,"IV1","payment_terms_absence_checked",flag)
            self.assertEqual(finding(s).route,"facts");self.assertIsNone(semantic_refs(s,"T04"))
        s=timing_snapshot();next(d for d in s.documents if d.doc_code=="IV1").sources["payment_terms_absence_checked"].verification="ocr"
        self.assertEqual(finding(s).route,"facts")

    def test_complete_free_terms_use_all_refs_not_a_five_field_shortcut(self):
        s=timing_snapshot("Shipment then T/T within 3 months")
        self.assertEqual(finding(s).route,"semantic")
        refs=semantic_refs(s,"T04")
        self.assertGreater(len(refs),19)
        self.assertTrue({"PI1.payment_date","PI1.remitter_name","BL1.shipment_date","CD1.date","D1.borrower"}<=refs)

    def test_provided_order_requires_link_dates_and_its_own_complete_terms(self):
        from tests.test_business_review_payment_method import add_order
        s=timing_snapshot("T/T");order=add_order(s,"T/T")
        fact(s,"O1","date",None)
        self.assertIsNone(semantic_refs(s,"T04"))
        fact(s,"O1","date","2026-01-02")
        self.assertEqual(finding(s,"T04:contract:O1").status,"pass")
        self.assertTrue({"O1.date","O1.contract_no","O1.payment_terms"}<=semantic_refs(s,"T04"))
        fact(s,"O1","payment_terms",None)
        self.assertIsNone(semantic_refs(s,"T04"))
        self.assertNotIn("payment_terms_absence_checked",order.fields)

    def test_declaration_may_link_to_related_invoice_number(self):
        s=timing_snapshot();fact(s,"IV1","invoice_no","INV-123");fact(s,"CD1","contract_no","INV-123")
        self.assertEqual(finding(s,"T04:contract:CD1").status,"pass")
        fact(s,"IV1","contract_no","OTHER")
        self.assertEqual(finding(s,"T04:contract:CD1").route,"facts")

    def test_default_failure_is_kept_despite_an_unknown_optional_transport_date(self):
        s=timing_snapshot();fact(s,"D1","drawdown_date","2026-05-01");fact(s,"BL1","shipment_date",None)
        self.assertEqual(finding(s).status,"fail")
        self.assertEqual(finding(s,"T04:contract:BL1").route,"facts")

    def test_prepayment_is_not_automatically_default_pass(self):
        s=timing_snapshot();fact(s,"D1","drawdown_date","2026-01-30")
        self.assertEqual((finding(s).status,finding(s).route),("pending","semantic"))

    def test_date_contract_rejects_ambiguous_or_noncanonical_values(self):
        self.assertEqual(iso_date("2024-02-29"),date(2024,2,29))
        for value in ("2026-02-29","20260131","2026-W05-6","2026/01/31","2026-1-31",True,date(2026,1,31)," 2026-01-31"):
            with self.subTest(value=value),self.assertRaises(ValueError):iso_date(value)

    def test_low_quality_and_stale_dates_stay_pending(self):
        for mode in ("unknown","low","stale"):
            s=timing_snapshot();ev=next(d for d in s.documents if d.doc_code=="IV1").sources["date"]
            ev.verification="ocr";ev.confidence=.89 if mode=="low" else .99
            if mode=="unknown":ev.verification="unknown"
            if mode=="stale":ev.value="2025-01-01"
            self.assertEqual(finding(s,"T04:contract:IV1").route,"facts")


class TradeDateRoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_cannot_override_independent_date_violation(self):
        s=timing_snapshot("T/T within three months after shipment");fact(s,"PI1","payment_date","2026-05-01")
        async def judge(snapshot,item):
            return ModelJudgment(status="pass",reason="synthetic routing only",evidence_refs=sorted(semantic_refs(snapshot,item.rule_id)),model_version="synthetic")
        llm=SimpleNamespace(judge=AsyncMock(side_effect=judge))
        report=await run_review(s,llm=llm)
        self.assertEqual(next(f for f in report.findings if f.id=="T04").lane,"llm")
        self.assertEqual(next(f for f in report.findings if f.id=="T04:payment:PI1").status,"fail")
        self.assertFalse(report.ready_to_complete)

    async def test_incomplete_timing_facts_never_call_models_for_t04(self):
        s=timing_snapshot("T/T");fact(s,"PI1","payment_date",None)
        calls=[]
        async def judge(snapshot,item):calls.append(item.id);return None
        await run_review(s,llm=SimpleNamespace(judge=judge))
        self.assertNotIn("T04",calls)
