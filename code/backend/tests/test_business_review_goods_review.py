"""Synthetic independent review evidence, separate from parser quality samples."""
from copy import deepcopy
import unittest
from pydantic import ValidationError

from app.business_review.goods_review import GoodsReviewInput
from app.business_review.trade_goods import project_goods,META
from app.business_review.dataset import gold_snapshot
from app.business_review.rules import evaluate
from tests.test_business_review import fact


def payload(context,code,values):
    document=next(d for d in context['documents'] if d['doc_code']==code)
    return dict(input_digest=context['input_digest'],doc_code=code,file_sha256=document['file_sha256'],
        page_count=document['page_count'],all_pages_checked=True,references='none',expected_rows=len(values),
        rows=[dict(value=value,cells={k:[dict(page=1,quote=v)] for k,v in value.items()}) for value in values],
        reason='合成用例由独立审核人核读整份原件及商品范围，不计OCR准确率')


def quantity(description='Steel A',amount='40'):
    return dict(description=description,quantity=amount,unit='MT')


class GoodsReadTests(unittest.TestCase):
    def context(self):
        return dict(input_digest='a'*64,documents=[dict(doc_code='CT1',file_sha256='b'*64,page_count=2)])

    def sample(self):return payload(self.context(),'CT1',[quantity()])

    def publish(self,s,code,rows,audit='synthetic-audit'):
        doc=next(d for d in s.documents if d.doc_code==code)
        doc.file_sha256='b'*64;doc.page_count=2
        p=GoodsReviewInput.model_validate(payload(dict(input_digest=s.digest,
            documents=[dict(doc_code=code,file_sha256=doc.file_sha256,page_count=2)]),code,rows))
        fact(s,code,'line_items',p.values,verification='reviewer')
        return dict(audit_id=audit,review=p.model_dump(),after=p.values,file_sha256=doc.file_sha256)

    def test_quantity_only_table_requires_no_unprinted_price_currency_or_number(self):
        p=GoodsReviewInput.model_validate(self.sample())
        self.assertEqual(p.values,[quantity()])

    def test_precision_and_printed_numeric_format_are_preserved_without_float(self):
        raw=self.sample();row=raw['rows'][0]
        row['value']['quantity']='9,007,199,254,740,993.0100';row['cells']['quantity'][0]['quote']=row['value']['quantity']
        p=GoodsReviewInput.model_validate(raw)
        self.assertEqual(p.values[0]['quantity'],'9007199254740993.0100')
        self.assertEqual(p.rows[0].cells['quantity'][0].quote,'9,007,199,254,740,993.0100')

    def test_strict_types_and_unrecognized_trust_claims_are_rejected(self):
        for key,value in [('all_pages_checked','true'),('expected_rows',True),('page_count','2'),('verification','reviewer')]:
            with self.subTest(key=key):
                raw=self.sample();raw[key]=value
                with self.assertRaises(ValidationError):GoodsReviewInput.model_validate(raw)
        for value in (40,40.0,True,None):
            raw=self.sample();raw['rows'][0]['value']['quantity']=value
            with self.assertRaises(ValidationError):GoodsReviewInput.model_validate(raw)

    def test_complete_scope_and_stated_row_count_are_mandatory(self):
        for key,value in [('all_pages_checked',False),('references','missing'),('expected_rows',2),('reason',' '*30)]:
            raw=self.sample();raw[key]=value
            with self.assertRaises(ValidationError):GoodsReviewInput.model_validate(raw)

    def test_every_cell_has_its_own_matching_original_text(self):
        for change in ('missing','extra','mismatch','split_number','score','bool_page','outside_page','bad_box'):
            with self.subTest(change=change):
                raw=self.sample();cells=raw['rows'][0]['cells']
                if change=='missing':cells.pop('quantity')
                elif change=='extra':cells['unknown']=cells['unit']
                elif change=='mismatch':cells['quantity'][0]['quote']='41'
                elif change=='split_number':cells['quantity']=[dict(page=1,quote='4'),dict(page=2,quote='0')]
                elif change=='score':cells['unit'][0]['score']=1
                elif change=='bool_page':cells['unit'][0]['page']=True
                elif change=='outside_page':cells['unit'][0]['page']=3
                elif change=='bad_box':cells['unit'][0]['bbox']=[.9,.2,.1,.5]
                with self.assertRaises(ValidationError):GoodsReviewInput.model_validate(raw)

    def test_description_continuation_keeps_each_original_page(self):
        s=gold_snapshot('8');record=self.publish(s,'CT1',[quantity('Steel A grade 2')])
        record['review']['rows'][0]['cells']['description']=[dict(page=1,quote='Steel A'),dict(page=2,quote='grade 2')]
        project_goods(s,[],{'CT1':record})
        doc=next(d for d in s.documents if d.doc_code=='CT1')
        self.assertEqual(doc.fields[META]['status'],'ready')
        refs=doc.fields[META]['rows'][0]['refs']['description']
        self.assertEqual([doc.sources[ref.split('.',1)[1]].page for ref in refs],[1,2])
        self.assertTrue(all(doc.sources[ref.split('.',1)[1]].verification=='reviewer' for ref in refs))

    def test_audited_rows_reach_quantity_rules_but_missing_prices_stay_pending(self):
        s=gold_snapshot('8')
        reviews={code:self.publish(s,code,rows) for code,rows in {
            'CT1':[quantity('Steel A','40'),quantity('Steel B','60')],
            'IV1':[quantity('Steel A','50'),quantity('Steel B','50')]}.items()}
        project_goods(s,[],reviews)
        result={f.id:f for f in evaluate(s)}
        self.assertEqual([result[k].status for k in ('T09','T09:item:0','T09:item:1')],['fail','fail','pass'])
        self.assertEqual(result['T10'].status,'pending')
        self.assertTrue(any(e.verification=='reviewer' for e in result['T09:item:0'].evidence))

    def test_changed_file_value_or_unverified_collection_cannot_use_prior_review(self):
        for change in ('file','page_count','value','proof','audit_values'):
            with self.subTest(change=change):
                s=gold_snapshot('8');record=self.publish(s,'CT1',[quantity()]);doc=s.documents[0]
                if change=='file':doc.file_sha256='c'*64
                elif change=='page_count':doc.page_count=1
                elif change=='value':doc.fields['line_items'][0]['quantity']='30'
                elif change=='proof':doc.sources['line_items'].verification='unknown'
                elif change=='audit_values':record['after']=[quantity(amount='30')]
                project_goods(s,[],{'CT1':record})
                self.assertEqual(doc.fields[META]['status'],'needs_review')
                self.assertFalse(any(k.startswith('_records.line_items[') for k in doc.fields))

    def test_new_review_audit_invalidates_same_values(self):
        s=gold_snapshot('8');record=self.publish(s,'CT1',[quantity()]);project_goods(s,[],{'CT1':record});before=s.digest
        newer=deepcopy(record);newer['audit_id']='new-synthetic-audit'
        project_goods(s,[],{'CT1':newer})
        self.assertNotEqual(s.digest,before)
