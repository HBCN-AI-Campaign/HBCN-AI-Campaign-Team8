"""Synthetic business scope tests; no real OCR or legal-identity accuracy claim."""
import unittest
import asyncio
from copy import deepcopy

from app.business_review.dataset import gold_snapshot
from app.business_review.rules import evaluate
from app.business_review.contracts import ReviewDocument, Snapshot
from app.business_review.decision import semantic_refs, valid_evidence, supported_answer, ModelJudgment
from app.business_review.graph import run_review
from tests.test_business_review import fact


def finding(snapshot):return next(f for f in evaluate(snapshot) if f.id=='T05')


class TradeSellerTests(unittest.TestCase):
    def test_provided_waybill_seller_is_not_omitted(self):
        s=gold_snapshot('8');fact(s,'BL1','seller','Different supplier')
        self.assertEqual((finding(s).status,finding(s).route),('pending','semantic'))
        self.assertIn('Different supplier',finding(s).reason)

    def test_missing_waybill_seller_does_not_pass_on_other_three_documents(self):
        s=gold_snapshot('8')
        self.assertEqual((finding(s).status,finding(s).route),('pending','facts'))
        self.assertIn('BL1.seller',finding(s).reason)

    def prepared(self):
        s=gold_snapshot('8');fact(s,'BL1','seller','EFG有限公司')
        return s

    def add_order(self,s,code='OR1',seller='EFG有限公司'):
        s.documents.append(ReviewDocument(doc_code=code,type_code='COMMERCIAL_ORDER'))
        fact(s,code,'seller',seller)

    def test_all_provided_orders_and_waybills_are_included(self):
        s=self.prepared();self.add_order(s);self.add_order(s,'OR2','Different seller')
        s.documents.append(ReviewDocument(doc_code='BL2',type_code='WAYBILL'))
        fact(s,'BL2','seller','Another shipper')
        f=finding(s)
        self.assertEqual((f.status,f.route),('pending','semantic'))
        self.assertTrue({'CT1.seller','IV1.seller','PI1.payee','BL1.seller','OR1.seller','OR2.seller','BL2.seller'}<={e.ref for e in f.evidence})
        self.assertIn('Different seller',f.reason);self.assertIn('Another shipper',f.reason)

    def test_optional_documents_not_supplied_do_not_create_missing_sellers(self):
        s=gold_snapshot('8');s.documents=[d for d in s.documents if d.type_code!='WAYBILL']
        self.assertEqual(finding(s).status,'pass')
        s=self.prepared();self.add_order(s)
        self.assertEqual(finding(s).status,'pass')

    def test_customs_transport_party_is_not_treated_as_the_supplier(self):
        s=self.prepared();fact(s,'CD1','seller','Synthetic transport company')
        self.assertEqual(finding(s).status,'pass')
        self.assertNotIn('CD1.seller',{e.ref for e in finding(s).evidence})

    def test_absent_party_does_not_hide_other_known_name_observations(self):
        s=self.prepared();self.add_order(s,'OR1','Different seller')
        next(d for d in s.documents if d.doc_code=='IV1').fields.pop('seller')
        f=finding(s)
        self.assertEqual((f.status,f.route),('pending','facts'))
        self.assertIn('IV1.seller',f.reason);self.assertIn('Different seller',f.reason)
        self.assertIn('EFG有限公司',f.reason)
        self.assertIsNone(semantic_refs(s,'T05'))

    def test_untrusted_changed_or_nontext_names_never_pass(self):
        for change in ('low','stale','unknown','empty','list','number','boolean'):
            with self.subTest(change=change):
                s=self.prepared();doc=next(d for d in s.documents if d.doc_code=='BL1')
                if change=='low':doc.sources['seller'].verification='ocr';doc.sources['seller'].confidence=.89
                elif change=='stale':doc.fields['seller']='Edited without source'
                elif change=='unknown':doc.sources['seller'].verification='unknown'
                else:fact(s,'BL1','seller',{'empty':'  ','list':['EFG有限公司'],'number':1,'boolean':True}[change])
                self.assertEqual((finding(s).status,finding(s).route),('pending','facts'))
                self.assertIsNone(semantic_refs(s,'T05'))

    def test_normalization_only_handles_layout_case_and_width(self):
        s=self.prepared()
        for code,key,value in [('CT1','seller','ACME LTD'),('IV1','seller','ＡＣＭＥ ＬＴＤ'),
                               ('PI1','payee','acme ltd'),('BL1','seller','  Acme Ltd  ')]:fact(s,code,key,value)
        self.assertEqual(finding(s).status,'pass')
        fact(s,'BL1','seller','ACME HOLDINGS LTD')
        self.assertEqual((finding(s).status,finding(s).route),('pending','semantic'))
        fact(s,'BL1','seller','ACME2 LTD')
        self.assertEqual(finding(s).status,'pending')

    def test_multiple_core_trades_require_allocation_instead_of_selecting_first(self):
        for code in ('CT1','IV1','PI1'):
            with self.subTest(code=code):
                s=self.prepared();d=next(d for d in s.documents if d.doc_code==code)
                s.documents.append(d.model_copy(update={'doc_code':code+'B'},deep=True))
                self.assertEqual((finding(s).status,finding(s).route),('pending','facts'))
                self.assertIsNone(semantic_refs(s,'T05'))

    def test_semantic_context_covers_every_provided_order_and_waybill(self):
        s=self.prepared();self.add_order(s,'OR1','Different seller')
        restored=Snapshot.model_validate_json(s.model_dump_json())
        refs=semantic_refs(restored,'T05')
        self.assertEqual(refs,{'CT1.seller','IV1.seller','PI1.payee','BL1.seller','OR1.seller'})
        self.assertTrue(valid_evidence(restored,list(refs)))
        self.assertFalse(supported_answer(restored,finding(restored),['CT1.seller','IV1.seller','PI1.payee']))
        self.assertTrue(supported_answer(restored,finding(restored),list(refs)))

    def test_model_cannot_pass_by_omitting_the_disagreeing_order(self):
        class Partial:
            certificate=None
            async def judge(self,s,f):
                return ModelJudgment(status='pass',reason='Synthetic incomplete answer',
                    evidence_refs=['CT1.seller','IV1.seller','PI1.payee'],model_version='synthetic-no-quality-claim')
        s=self.prepared();self.add_order(s,'OR1','Different seller')
        report=asyncio.run(run_review(s,decision=Partial(),llm=Partial()))
        f=next(f for f in report.findings if f.id=='T05')
        self.assertEqual((f.status,f.lane),('pending','rule'))
        self.assertTrue(any('有效证据' in note for note in f.notes))

    def test_missing_waybill_fact_never_reaches_the_models(self):
        class Observe:
            certificate=None
            calls=[]
            async def judge(self,s,f):self.calls.append(f.rule_id)
        provider=Observe();s=gold_snapshot('8')
        report=asyncio.run(run_review(s,decision=provider,llm=provider))
        self.assertNotIn('T05',provider.calls)
        self.assertEqual(next(f for f in report.findings if f.id=='T05').route,'facts')


if __name__=='__main__':unittest.main()
