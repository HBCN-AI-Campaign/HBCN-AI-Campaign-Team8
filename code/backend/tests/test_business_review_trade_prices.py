from copy import deepcopy
from decimal import localcontext
import unittest

from app.business_review.dataset import gold_snapshot
from app.business_review.rules import evaluate
from app.business_review.trade_goods import project_goods
from tests.test_business_review import fact
from tests.test_business_review_trade_goods import receipts,item
from app.business_review.decision import semantic_refs,valid_evidence
from app.business_review.contracts import Snapshot


def price_item(name,price,unit='MT',currency='CNY'):
    return {**item(name,'1',unit), 'unit_price':price,'currency':currency}


def price_snapshot(upper=None,invoice=None):
    s=gold_snapshot('8')
    for code in ('CT1','IV1'):
        for key,value in dict(unit_price='1',price_unit='MT',currency='CNY',
                              goods_or_service='Mixed steel',tax_basis='exclusive').items():
            fact(s,code,key,value)
    fact(s,'CT1','floating_price',False)
    raw=receipts(s,{'CT1':upper or [price_item('Steel A','1'),price_item('Steel B','2')],
                    'IV1':invoice or [price_item('Steel A','1'),price_item('Steel B','3')]})
    project_goods(s,raw)
    doc=next(d for d in s.documents if d.doc_code=='CT1')
    fact(s,'CT1','trade_terms_scope',dict(file_sha256=doc.file_sha256,page_count=doc.page_count,
        all_pages_checked=True,references='none',clauses='Synthetic complete fixed unit pricing terms, exclusive of tax'))
    return s,raw


def findings(s):return {f.id:f for f in evaluate(s) if f.rule_id=='T10'}


class GoodsPriceTests(unittest.TestCase):
    def test_first_scalar_price_does_not_hide_another_goods_price_difference(self):
        s,_=price_snapshot()
        f=findings(s)
        self.assertEqual(f['T10'].status,'fail')
        self.assertEqual(f['T10:item:0'].status,'pass')
        self.assertEqual(f['T10:item:1'].status,'fail')

    def test_legacy_receipt_missing_item_scope_does_not_use_scalar_price(self):
        s,_=price_snapshot()
        for d in s.documents:
            if d.doc_code in {'CT1','IV1'}:
                d.fields.pop('line_items');d.sources.pop('line_items')
        project_goods(s,[])
        self.assertEqual(findings(s)['T10'].status,'pending')

    def test_each_price_has_current_cell_sources_and_survives_serialization(self):
        s,raw=price_snapshot()
        raw[0]['fields'][0]['row_results'][1]['cells']['unit_price']['sources'].append(
            dict(page=2,bbox=[.1,.1,.5,.2],text='2',score=.99))
        project_goods(s,raw)
        restored=Snapshot.model_validate_json(s.model_dump_json())
        f=findings(restored)['T10:item:1']
        self.assertTrue(valid_evidence(restored,[e.ref for e in f.evidence]))
        self.assertTrue({1,2}<={e.page for e in f.evidence})
        self.assertTrue({'CT1._records.line_items[1].unit_price:0',
                         'IV1._records.line_items[1].unit_price:0'}<={e.ref for e in f.evidence})

    def test_reordered_invoice_can_be_a_unique_subset(self):
        s,_=price_snapshot(invoice=[price_item('STEEL\n B','2')])
        self.assertEqual(findings(s)['T10'].status,'pass')

    def test_duplicate_or_different_grade_is_not_matched_by_position(self):
        for upper,invoice in (([price_item('Steel A','1'),price_item('Steel A','2')],[price_item('Steel A','1')]),
                              ([price_item('Steel A','1')],[price_item('Steel A','1'),price_item('Steel A','1')]),
                              ([price_item('Steel A grade 1','1')],[price_item('Steel A grade 2','1')])):
            with self.subTest(upper=upper,invoice=invoice):
                s,_=price_snapshot(upper,invoice)
                self.assertEqual(findings(s)['T10'].status,'pending')

    def test_unknown_goods_does_not_hide_another_known_price_difference(self):
        s,_=price_snapshot(invoice=[price_item('Steel A','2'),price_item('Unknown','1')])
        f=findings(s)
        self.assertEqual([f[key].status for key in ('T10','T10:item:0','T10:item:1')],['fail','fail','pending'])

    def test_metric_price_conversion_retains_all_digits_under_low_precision(self):
        s,_=price_snapshot([price_item('Steel A','9007199254740993123456789123.456')],
                          [price_item('Steel A','9007199254740993123456789.123457','kg')])
        fact(s,'IV1','price_unit','kg')
        with localcontext() as context:
            context.prec=6
            f=findings(s)
            self.assertEqual(f['T10'].status,'fail')
            self.assertIn('9007199254740993123456789123.457',f['T10:item:0'].reason)
        s,_=price_snapshot([price_item('Steel A','1234.56')],[price_item('Steel A','1.23456','kg')])
        fact(s,'IV1','price_unit','kg')
        self.assertEqual(findings(s)['T10'].status,'pass')

    def test_pieces_coils_and_unknown_price_denominators_are_not_inferred(self):
        for left,right,expected in (('PCS','PCS','pass'),('COILS','COILS','pass'),('PCS','COILS','pending')):
            with self.subTest(left=left,right=right):
                s,_=price_snapshot([price_item('Steel A','1',left)],[price_item('Steel A','1',right)])
                fact(s,'CT1','price_unit',left);fact(s,'IV1','price_unit',right)
                self.assertEqual(findings(s)['T10'].status,expected)
        for basis in ('per 100 kg','ton',''):
            s,_=price_snapshot();fact(s,'CT1','price_unit',basis)
            self.assertEqual(findings(s)['T10'].status,'pending')

    def test_quantity_unit_does_not_imply_a_different_price_denominator(self):
        s,_=price_snapshot([price_item('Steel A','1','PCS')],[price_item('Steel A','1','PCS')])
        self.assertEqual(findings(s)['T10'].status,'pending')
        self.assertIn('逐行计价基准',findings(s)['T10:item:0'].reason)

    def test_unknown_tax_currency_and_floating_boolean_cannot_pass(self):
        for code,key,value in (('IV1','tax_basis',None),('IV1','tax_basis','inclusive'),
                               ('IV1','currency','USD'),('CT1','currency','人民币'),
                               ('CT1','floating_price','false')):
            with self.subTest(code=code,key=key,value=value):
                s,_=price_snapshot(invoice=[price_item('Steel A','1')])
                fact(s,code,key,value)
                self.assertEqual(findings(s)['T10'].status,'pending')

    def test_row_currency_conflict_cannot_pass_on_document_currency(self):
        s,_=price_snapshot(invoice=[price_item('Steel A','1',currency='USD')])
        self.assertEqual(findings(s)['T10'].status,'pending')

    def test_complete_terms_scope_is_required_and_bound_to_the_current_pdf(self):
        for change in ('missing','ocr','digest','pages','references'):
            with self.subTest(change=change):
                s,_=price_snapshot();d=next(d for d in s.documents if d.doc_code=='CT1')
                if change=='missing':d.fields.pop('trade_terms_scope')
                elif change=='ocr':d.sources['trade_terms_scope'].verification='ocr'
                else:
                    value=deepcopy(d.fields['trade_terms_scope'])
                    if change=='digest':value['file_sha256']='d'*64
                    elif change=='pages':value['page_count']=1
                    else:value['references']='missing'
                    fact(s,'CT1','trade_terms_scope',value)
                self.assertEqual(findings(s)['T10'].status,'pending')
                self.assertFalse(any(':item:' in k for k in findings(s)))

    def test_stale_or_low_quality_price_cells_cannot_be_used(self):
        for change in ('collection','cell','score'):
            with self.subTest(change=change):
                s,raw=price_snapshot()
                d=next(d for d in s.documents if d.doc_code=='CT1')
                if change=='collection':d.fields['line_items']=deepcopy(d.fields['line_items']);d.fields['line_items'][0]['unit_price']='100'
                elif change=='cell':d.fields['_records.line_items[0].unit_price:0']='100'
                else:
                    raw[0]['fields'][0]['row_results'][0]['cells']['unit_price']['sources'][0]['score']=.89
                    project_goods(s,raw)
                f=findings(s)
                if change=='cell':
                    self.assertEqual(f['T10:item:0'].status,'pending')
                    self.assertEqual(f['T10:item:1'].status,'fail')
                    self.assertEqual(f['T10'].status,'fail')
                else:self.assertEqual(f['T10'].status,'pending')

    def test_fixed_order_prices_have_their_own_scope_and_item_findings(self):
        from app.business_review.contracts import ReviewDocument
        s,raw=price_snapshot(invoice=[price_item('Steel A','1')])
        s.documents.append(ReviewDocument(doc_code='OR1',type_code='COMMERCIAL_ORDER'))
        ct=next(d for d in s.documents if d.doc_code=='CT1')
        for key,value in dict(contract_no=ct.fields['contract_no'],order_no='SYNTHETIC-ORDER',
                              currency='CNY',price_unit='MT',tax_basis='exclusive',floating_price=False).items():
            fact(s,'OR1',key,value)
        extra=receipts(s,{'OR1':[price_item('Steel A','2')]})
        order=s.documents[-1]
        fact(s,'OR1','trade_terms_scope',dict(file_sha256=order.file_sha256,page_count=order.page_count,
            all_pages_checked=True,references='none',clauses='Synthetic fixed order price, tax exclusive'))
        project_goods(s,raw+extra)
        f=findings(s)
        self.assertEqual(f['T10'].status,'pass')
        self.assertEqual(f['T10:OR1'].status,'fail')
        self.assertEqual(f['T10:OR1:item:0'].status,'fail')
        fact(s,'OR1','floating_price',True)
        fact(s,'OR1','floating_price_clause','Synthetic: agreed adjusted order price applies to Steel A')
        self.assertEqual(findings(s)['T10:OR1'].route,'semantic')
        refs=semantic_refs(s,'T10')
        self.assertTrue(refs)
        self.assertIn('OR1.floating_price_clause',refs)
        self.assertIn('OR1._records.line_items[0].unit_price:0',refs)
        self.assertIn('CT1.floating_price',refs)
        fact(s,'OR1','contract_no','OTHER-CONTRACT')
        self.assertEqual(findings(s)['T10:OR1'].status,'pending')
        self.assertNotIn('T10:OR1:item:0',findings(s))
        self.assertIsNone(semantic_refs(s,'T10'))

    def test_unlinked_invoice_does_not_generate_item_price_failures(self):
        s,_=price_snapshot();fact(s,'IV1','contract_no','OTHER')
        self.assertEqual(findings(s)['T10'].status,'pending')
        self.assertFalse(any(':item:' in k for k in findings(s)))

    def test_customs_comparison_is_separate_and_retains_precision_uncertainty(self):
        s,raw=price_snapshot(invoice=[price_item('Steel A','1')])
        extra=receipts(s,{'CD1':[price_item('Steel A','1.0001')]})
        for key,value in dict(currency='CNY',price_unit='MT',tax_basis='exclusive').items():fact(s,'CD1',key,value)
        project_goods(s,raw+extra)
        f=findings(s)
        self.assertEqual(f['T10'].status,'pass')
        self.assertEqual(f['T10:CD1'].status,'pending')
        self.assertIn('精度',f['T10:CD1:item:0'].reason)
        self.assertEqual(len(f),len([r for r in evaluate(s) if r.rule_id=='T10']))

    def test_floating_clause_is_shown_and_all_item_prices_are_required_for_models(self):
        s,_=price_snapshot();fact(s,'CT1','floating_price',True)
        self.assertEqual(findings(s)['T10'].route,'facts')
        fact(s,'CT1','floating_price_clause','Synthetic: Steel B price is subject to agreed adjustment.')
        f=findings(s)['T10']
        self.assertEqual((f.status,f.route),('pending','semantic'))
        self.assertIn('Steel B price',f.reason)
        refs=semantic_refs(s,'T10')
        self.assertTrue(refs)
        for code in ('CT1','IV1'):
            for index in (0,1):
                for key in ('description','currency','unit','unit_price'):
                    self.assertIn(f'{code}._records.line_items[{index}].{key}:0',refs)
        self.assertTrue(valid_evidence(s,list(refs)))
        d=next(d for d in s.documents if d.doc_code=='IV1')
        d.fields['_records.line_items[1].unit_price:0']='100'
        self.assertIsNone(semantic_refs(s,'T10'))

    def test_unknown_goods_scope_cannot_be_substituted_by_first_price_model_context(self):
        s,_=price_snapshot();fact(s,'CT1','floating_price',True)
        fact(s,'CT1','floating_price_clause','Synthetic floating price clause')
        project_goods(s,[])
        self.assertIsNone(semantic_refs(s,'T10'))
        self.assertEqual(findings(s)['T10'].route,'facts')

    def test_verified_scalar_observations_remain_visible_when_rows_are_unknown(self):
        s,_=price_snapshot();fact(s,'CT1','unit_price','5000');fact(s,'IV1','unit_price','4903.11')
        project_goods(s,[])
        f=findings(s)['T10']
        self.assertEqual((f.status,f.route),('pending','facts'))
        self.assertIn('5000',f.reason);self.assertIn('4903.11',f.reason)


if __name__=='__main__':unittest.main()
