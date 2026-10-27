from copy import deepcopy
from decimal import localcontext
import unittest

from app.business_review.dataset import gold_snapshot
from app.business_review.rules import evaluate
from tests.test_business_review import fact
from app.business_review.trade_goods import project_goods,META
from app.business_review.contracts import Snapshot
from app.business_review.decision import valid_evidence


def item(description,quantity,unit='MT'):
    return dict(description=description,quantity=quantity,unit=unit,unit_price='1',amount='100',currency='CNY')


def receipts(s,collections):
    result=[]
    for code,items in collections.items():
        doc=next(d for d in s.documents if d.doc_code==code)
        doc.file_sha256=('a' if code=='CT1' else 'b' if code=='IV1' else 'c')*64
        doc.page_count=2
        values=[dict(line_no=str(index+1),**row) for index,row in enumerate(items)]
        fact(s,code,'line_items',deepcopy(values),verification='ocr')
        doc.sources['line_items'].confidence=.99
        rows=[dict(value=deepcopy(value),status='accepted',issues=[],cells={
            key:dict(value=cell,issues=[],sources=[dict(page=1,bbox=[.1,.2,.8,.25],text=str(cell),score=.99)])
            for key,cell in value.items()}) for value in values]
        result.append(dict(doc_code=code,type_code=doc.type_code,source_sha256=doc.file_sha256,
            pdf_file=doc.sources['line_items'].file,fields=[dict(key='line_items',value=deepcopy(values),
                status='accepted',issues=[],row_results=rows)]))
    return result


class GoodsQuantityTests(unittest.TestCase):
    def test_waybill_quantity_rows_do_not_require_unprinted_invoice_columns(self):
        s=self.snapshot()
        original=receipts(s,{'BL1':[dict(description='Steel A',quantity='10',unit='MT')]})
        field=original[0]['fields'][0]
        field['value'][0].pop('line_no')
        field['row_results'][0]['value'].pop('line_no')
        field['row_results'][0]['cells'].pop('line_no')
        doc=next(d for d in s.documents if d.doc_code=='BL1')
        doc.fields['line_items']=deepcopy(field['value'])
        doc.sources['line_items'].value=deepcopy(field['value'])
        project_goods(s,original)
        self.assertEqual(doc.fields[META]['status'],'ready')
        self.assertEqual(doc.fields[META]['rows'][0]['value'],dict(description='Steel A',quantity='10',unit='MT'))

    def snapshot(self):
        s=gold_snapshot('8')
        for code in ('CT1','IV1'):
            fact(s,code,'goods_or_service','Mixed steel')
            fact(s,code,'quantity','100')
            fact(s,code,'quantity_unit','MT')
        return s

    def finding(self,s):
        return next(f for f in evaluate(s) if f.id=='T09')

    def prepared(self,upper=None,invoice=None):
        s=self.snapshot()
        r=receipts(s,{'CT1':upper or [item('Steel A','40'),item('Steel B','60')],
                      'IV1':invoice or [item('Steel A','40'),item('Steel B','50')]})
        project_goods(s,r)
        return s,r

    def test_unknown_item_scope_cannot_pass_on_equal_aggregate(self):
        s=self.snapshot()
        for code in ('CT1','IV1'):fact(s,code,'line_items',None,verification='unknown')
        self.assertEqual((self.finding(s).status,self.finding(s).route),('pending','facts'))

    def test_legacy_server_receipt_without_any_item_field_cannot_use_scalar_fallback(self):
        s=self.snapshot()
        # Offline manual gold can describe one known goods fact. The service
        # projection must not infer that same scope from a legacy parser omission.
        self.assertEqual(self.finding(s).status,'pass')
        original=[dict(doc_code=d.doc_code,type_code=d.type_code,fields=[])
                  for d in s.documents if d.doc_code in {'CT1','IV1'}]
        project_goods(s,original)
        self.assertEqual((self.finding(s).status,self.finding(s).route),('pending','facts'))

    def test_mixed_goods_need_cell_evidence_even_when_aggregate_matches(self):
        s=self.snapshot()
        fact(s,'CT1','line_items',[dict(description='Steel A',quantity='40',unit='MT'),
                                  dict(description='Steel B',quantity='60',unit='MT')])
        fact(s,'IV1','line_items',[dict(description='Steel A',quantity='50',unit='MT'),
                                  dict(description='Steel B',quantity='50',unit='MT')])
        self.assertEqual(self.finding(s).status,'pending')

    def test_known_item_overrun_cannot_be_offset_by_another_product(self):
        s,_=self.prepared(invoice=[item('Steel A','50'),item('Steel B','50')])
        findings={f.id:f for f in evaluate(s)}
        self.assertEqual(findings['T09'].status,'fail')
        self.assertEqual(findings['T09:item:0'].status,'fail')
        self.assertEqual(findings['T09:item:1'].status,'pass')
        self.assertIn('Steel A',findings['T09:item:0'].reason)
        self.assertIn('50000',findings['T09:item:0'].reason)

    def test_order_and_printed_line_number_do_not_define_goods_identity(self):
        s,_=self.prepared(invoice=[item('STEEL\n B','50'),item('Steel A','39')])
        self.assertEqual(self.finding(s).status,'pass')
        s,_=self.prepared(invoice=[item('Steel A grade 2','40')])
        self.assertEqual(self.finding(s).status,'pending')

    def test_partial_invoice_can_use_a_unique_subset_of_contract_goods(self):
        s,_=self.prepared(invoice=[item('Steel B','30')])
        self.assertEqual(self.finding(s).status,'pass')

    def test_unmatched_item_does_not_hide_another_known_overrun(self):
        s,_=self.prepared(invoice=[item('Steel A','41'),item('Steel C','1')])
        findings={f.id:f for f in evaluate(s)}
        self.assertEqual(findings['T09'].status,'fail')
        self.assertEqual(findings['T09:item:0'].status,'fail')
        self.assertEqual(findings['T09:item:1'].status,'pending')

    def test_duplicate_description_does_not_select_first_or_sum_without_allocation(self):
        for upper,invoice in (([item('Steel A','40'),item('Steel A','60')],[item('Steel A','50')]),
                              ([item('Steel A','40')],[item('Steel A','30'),item('Steel A','30')])):
            with self.subTest(upper=upper,invoice=invoice):
                s,_=self.prepared(upper,invoice)
                self.assertEqual(self.finding(s).status,'pending')

    def test_metric_conversion_is_exact_even_under_low_decimal_precision(self):
        s,_=self.prepared([item('Steel A','9007199254740993123456789.123456')],
                          [item('Steel A','9007199254740993123456789123.457','kg')])
        with localcontext() as context:
            context.prec=6
            self.assertEqual(self.finding(s).status,'fail')
            self.assertIn('9007199254740993123456789123.456',self.finding(s).reason if ':item:' in self.finding(s).id
                          else next(f.reason for f in evaluate(s) if f.id=='T09:item:0'))

    def test_pieces_and_coils_are_distinct_and_ambiguous_ton_is_unavailable(self):
        for left,right,expected in (('COILS','PCS','pending'),('PCS','PCS','pass'),('MT','kg','pass')):
            with self.subTest(left=left,right=right):
                s,_=self.prepared([item('Steel A','40',left)],[item('Steel A','39',right)])
                self.assertEqual(self.finding(s).status,expected)
        s,r=self.prepared()
        r[0]['fields'][0]['value'][0]['unit']='ton'
        project_goods(s,r)
        self.assertEqual(self.finding(s).status,'pending')

    def test_bad_cell_or_collection_prevents_all_row_publication(self):
        for change in ('low','wrong','missing','page','row_status','field_status','field_issues','count'):
            with self.subTest(change=change):
                s=self.snapshot();r=receipts(s,{'CT1':[item('Steel A','40')],'IV1':[item('Steel A','39')]})
                f=r[0]['fields'][0];row=f['row_results'][0];cell=row['cells']['quantity']
                if change=='low':cell['sources'][0]['score']=.89
                elif change=='wrong':cell['value']='400'
                elif change=='missing':cell['sources']=[]
                elif change=='page':cell['sources'][0]['page']=3
                elif change=='row_status':row['status']='needs_review'
                elif change=='field_status':f['status']='needs_review'
                elif change=='field_issues':f['issues']=['INCOMPLETE']
                else:f['row_results']=[]
                project_goods(s,r)
                self.assertEqual(self.finding(s).status,'pending')
                doc=next(d for d in s.documents if d.doc_code=='CT1')
                self.assertEqual(doc.fields[META]['status'],'needs_review')
                self.assertFalse(any(k.startswith('_records.line_items') for k in doc.fields))

    def test_source_digest_and_current_collection_must_match(self):
        for change in ('digest','collection','proof','no_receipt'):
            with self.subTest(change=change):
                s=self.snapshot();r=receipts(s,{'CT1':[item('Steel A','40')],'IV1':[item('Steel A','39')]})
                doc=next(d for d in s.documents if d.doc_code=='CT1')
                if change=='digest':r[0]['source_sha256']='d'*64
                elif change=='collection':doc.fields['line_items']=[dict(line_no='1',**item('Steel A','400'))]
                elif change=='proof':doc.sources['line_items'].verification='unknown'
                else:r=r[1:]
                project_goods(s,r)
                self.assertEqual(self.finding(s).status,'pending')

    def test_changed_cell_or_collection_after_projection_is_not_trusted(self):
        for change in ('cell','collection'):
            s,_=self.prepared()
            doc=next(d for d in s.documents if d.doc_code=='CT1')
            if change=='cell':doc.fields['_records.line_items[0].quantity:0']='400'
            else:doc.fields['line_items']=deepcopy(doc.fields['line_items']);doc.fields['line_items'][0]['quantity']='400'
            self.assertNotEqual(self.finding(s).status,'pass')

    def test_cross_page_cells_survive_serialization_and_are_valid_source_refs(self):
        s=self.snapshot();r=receipts(s,{'CT1':[item('Steel A','40')],'IV1':[item('Steel A','39')]})
        cells=r[0]['fields'][0]['row_results'][0]['cells']
        cells['description']['sources'].append(dict(page=2,bbox=[.1,.1,.8,.2],text='Steel A',score=.99))
        before=deepcopy(r)
        project_goods(s,r)
        self.assertEqual(r,before)
        restored=Snapshot.model_validate_json(s.model_dump_json())
        self.assertEqual(restored.digest,s.digest)
        finding=next(f for f in evaluate(restored) if f.id=='T09:item:0')
        self.assertTrue({1,2}.issubset({e.page for e in finding.evidence}))
        self.assertTrue(valid_evidence(restored,[e.ref for e in finding.evidence]))

    def test_support_documents_have_distinct_root_and_child_ids(self):
        s=self.snapshot();r=receipts(s,{'CT1':[item('Steel A','40'),item('Steel B','60')],
            'IV1':[item('Steel A','39'),item('Steel B','50')],
            'CD1':[item('Steel A','38'),item('Steel B','55')]})
        project_goods(s,r)
        findings={f.id:f for f in evaluate(s)}
        self.assertEqual(findings['T09'].status,'pass')
        self.assertEqual(findings['T09:CD1'].status,'fail')
        self.assertEqual(findings['T09:CD1:item:0'].status,'fail')
        self.assertEqual(findings['T09:CD1:item:1'].status,'pass')
        self.assertEqual(len(findings),len(evaluate(s)))

    def test_unlinked_contract_never_creates_item_differences(self):
        s,_=self.prepared(invoice=[item('Steel A','999')])
        fact(s,'IV1','contract_no','OTHER-CONTRACT')
        findings={f.id:f for f in evaluate(s)}
        self.assertEqual(findings['T09'].status,'pending')
        self.assertNotIn('T09:item:0',findings)

    def test_reprojection_removes_obsolete_cell_proofs(self):
        s,_=self.prepared()
        project_goods(s,[])
        self.assertEqual(self.finding(s).status,'pending')
        for doc in s.documents:
            self.assertFalse(any(key.startswith('_records.line_items[') for key in doc.sources))


if __name__=='__main__':unittest.main()
