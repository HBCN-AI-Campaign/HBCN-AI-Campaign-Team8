"""Completeness is independent of one high-confidence clause extraction."""
import unittest

from app.business_review.decision import semantic_refs, supported_answer
from app.business_review.dataset import gold_snapshot
from app.business_review.trade_terms import validate_scope
from tests.test_business_review import fact, result
from tests.test_business_review_payment_method import payment_snapshot, add_order
from tests.test_business_review_dates import timing_snapshot, finding
from tests.test_business_review_payee import payee_snapshot


class TradeTermsScopeTests(unittest.TestCase):
    def test_partial_allowed_payment_field_cannot_pass_or_reach_a_model(self):
        s=payment_snapshot();ct=s.documents[0]
        del ct.fields['trade_terms_scope'];del ct.sources['trade_terms_scope']
        original=s.digest
        f=result(s,'T13')
        self.assertEqual((f.status,f.route),('pending','facts'))
        self.assertTrue(any(e.field=='trade_terms_scope' and e.file for e in f.evidence))
        self.assertIsNone(semantic_refs(s,'T13'))
        self.assertEqual(s.digest,original)  # Rule execution must not mutate input.

    def test_scope_requires_independent_review_not_ocr_self_assertion(self):
        s=payment_snapshot();scope=s.documents[0].sources['trade_terms_scope']
        scope.verification='ocr';scope.confidence=.999
        self.assertEqual(result(s,'T13').route,'facts')
        self.assertIsNone(semantic_refs(s,'T13'))

    def test_missing_referenced_terms_and_unread_pages_stay_pending(self):
        for change in ({'references':'missing'},{'all_pages_checked':False}):
            with self.subTest(change=change):
                s=payment_snapshot();ct=s.documents[0]
                fact(s,'CT1','trade_terms_scope',{**ct.fields['trade_terms_scope'],**change})
                self.assertEqual(result(s,'T13').route,'facts')
                self.assertIsNone(semantic_refs(s,'T13'))

    def test_real_sha_page_count_and_strict_boolean_bind_scope(self):
        for change in ({'file_sha256':'0'*64},{'page_count':2},{'page_count':'1'},
                       {'all_pages_checked':'true'},{'all_pages_checked':1},{'clauses':' '},
                       {'references':'invented'},{'extra':'untrusted'}):
            with self.subTest(change=change):
                s=payment_snapshot();ct=s.documents[0]
                with self.assertRaises(ValueError):validate_scope({**ct.fields['trade_terms_scope'],**change},ct)

    def test_replacement_original_or_added_pages_invalidates_old_review(self):
        for key,value in (('file_sha256','0'*64),('page_count',2),('page_count',None)):
            with self.subTest(key=key):
                s=payment_snapshot();setattr(s.documents[0],key,value)
                self.assertEqual(result(s,'T13').route,'facts')
                self.assertIsNone(semantic_refs(s,'T13'))

    def test_local_allowed_token_cannot_hide_other_reviewed_conditions(self):
        s=payment_snapshot();ct=s.documents[0]
        fact(s,'CT1','trade_terms_scope',{**ct.fields['trade_terms_scope'],
             'clauses':'Page 1: T/T. Page 2: subject to L/C on buyer request.'})
        f=result(s,'T13');refs=semantic_refs(s,'T13')
        self.assertEqual((f.status,f.route),('pending','semantic'))
        self.assertTrue(supported_answer(s,f,list(refs)))
        self.assertFalse(supported_answer(s,f,list(refs-{'CT1.trade_terms_scope'})))

    def test_confirmed_difference_survives_incomplete_referenced_terms(self):
        s=payment_snapshot('L/C');ct=s.documents[0]
        fact(s,'CT1','trade_terms_scope',{**ct.fields['trade_terms_scope'],'references':'missing'})
        self.assertEqual(result(s,'T13').status,'fail')
        self.assertIsNone(semantic_refs(s,'T13'))

    def test_every_order_requires_its_own_current_full_scope(self):
        s=payment_snapshot();order=add_order(s)
        order.sources['trade_terms_scope'].verification='unknown'
        self.assertEqual(result(s,'T13').route,'facts')
        self.assertIsNone(semantic_refs(s,'T13'))

    def test_absence_claim_cannot_replace_missing_scope_for_default_deadline(self):
        s=timing_snapshot();ct=s.documents[0]
        del ct.fields['trade_terms_scope'];del ct.sources['trade_terms_scope']
        self.assertEqual(finding(s).route,'facts')
        self.assertEqual(finding(s,'T04:contract:IV1').status,'pass')
        self.assertIsNone(semantic_refs(s,'T04'))

    def test_matching_account_needs_full_scope_but_clear_difference_remains(self):
        s=payee_snapshot();ct=s.documents[0]
        del ct.fields['trade_terms_scope'];del ct.sources['trade_terms_scope']
        self.assertEqual(result(s,'T12').route,'facts')
        self.assertIsNone(semantic_refs(s,'T12'))
        fact(s,'PI1','payee_account','DIFFERENT123')
        self.assertEqual(result(s,'T12').status,'fail')

    def test_fixed_price_cannot_be_finalized_from_partial_contract(self):
        s=gold_snapshot('9')
        for code in ('CT1','IV1'):fact(s,code,'tax_basis','exclusive')
        fact(s,'CT1','floating_price',False)
        f=result(s,'T10')
        self.assertEqual((f.status,f.route),('pending','facts'))
        self.assertIn('5000',f.reason);self.assertIn('4903.11',f.reason)
        self.assertIsNone(semantic_refs(s,'T10'))

    def test_original_gold_is_not_silently_enriched_with_synthetic_scope(self):
        for pack in ('8','9','10'):
            s=gold_snapshot(pack);before=s.digest
            for rid in ('T04','T10','T12','T13'):result(s,rid)
            self.assertFalse(any('trade_terms_scope' in d.fields for d in s.documents))
            self.assertEqual(s.digest,before)
