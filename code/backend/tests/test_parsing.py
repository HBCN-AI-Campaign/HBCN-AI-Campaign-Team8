import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, InlineObject, Page, ParseError
from app.parsing.normalization import normalize
from app.parsing.pipeline import ParsingPipeline, apply_derived_field_rules, apply_facility_applicability, field_quality, page_quality, refresh_cached_decisions, refresh_parse_result, resolve, validate_candidate
from app.parsing.providers import OpenAICompatibleVisionProvider, PaddleHttpProvider, RoutedOcrProvider, TextInSdkProvider, safe_endpoint
from app.parsing.records import validate_record
from app.parsing.registry import A, FIELDS, guess_type, spec
from app.rule_engine import run_all


def page(number=1,text="123,456.78"):
    return Page(number,1000,1000,b"png",[Block(f"p{number}b0",text,[.1,.2,.5,.25],.99,"paddle_http")])


def candidate(value="123456.78",raw="123,456.78",state="clear",ids=None):
    return dict(key="amount",value=value,raw_value=raw,visual_state=state,block_ids=ids or ["p1b0"])


class ParserConfigTests(unittest.TestCase):
    def test_production_default_uses_textin_with_explicit_upload_permission(self):
        cfg=ParserSettings(_env_file=None)
        self.assertEqual(cfg.ocr_provider, "textin")
        self.assertFalse(cfg.textin_upload_authorized)


class NormalizationTests(unittest.TestCase):
    def test_known_form_label_may_include_a_letter_enumerator(self):
        from app.parsing.normalization import normalize_source
        from app.parsing.registry import C
        self.assertEqual(normalize_source('(e) 金额： 12,000,000.00', A), '12000000.00')
        self.assertEqual(normalize_source('(d) 币种： CNY', C), 'CNY')
        purpose=next(s for s in FIELDS['DRAWDOWN_INSTRUCTION'] if s['key']=='purpose')
        self.assertEqual(normalize_source('(i) 用途（请在授信函约定的用途范围内填写）：货款，技术服务费',purpose),'货款,技术服务费')
        for text in ('(e) 单价：12,000,000.00', '(e) 金额：12,000,000.00 99', '(e) 12,000,000.00'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                normalize_source(text,A)

    def test_exact_decimal(self):
        self.assertEqual(normalize("9,007,199,254,740,993.01","money"),"9007199254740993.01")
    def test_amount_not_unit_price_or_multiple_numbers(self):
        for value in ["3.14 CNY/MT","123 456","1.234,56","1e7",True,"nan"]:
            with self.subTest(value=value),self.assertRaises(ValueError): normalize(value,"money")
    def test_chinese_date_and_account(self):
        self.assertEqual(normalize("2026 年 10 月 12 日","date"),"2026-10-12")
        self.assertEqual(normalize("012-345678-901","account"),"012345678901")
    def test_ambiguous_and_invalid_date(self):
        for value in ["10/11/2026","2026-02-30"]:
            with self.assertRaises(ValueError): normalize(value,"date")
    def test_currency_semantics(self):
        self.assertEqual(normalize("人民币","currency_code"),"CNY")
        with self.assertRaises(ValueError): normalize("$","currency_code")

    def test_unambiguous_punctuation_and_bilingual_currency(self):
        self.assertEqual(normalize('(CNY)','currency_code'),'CNY')
        self.assertEqual(normalize('CNY 人民币','currency_code'),'CNY')
        self.assertEqual(normalize('OCT. 29,2025','date'),'2025-10-29')
        with self.assertRaises(ValueError):normalize('USD 人民币','currency_code')

    def test_quantity_unit_is_not_silently_discarded(self):
        with self.assertRaises(ValueError):normalize('89860千克','decimal')


class EvidenceTests(unittest.TestCase):
    def test_field_quality_reports_stage_signals_without_candidate_values(self):
        diagnostic=field_quality({
            'key':'amount','data_type':'money','status':'needs_review','required':True,
            'value':None,'source':None,'issues':['NO_VALUE'],
            'candidates':[{'method':'ocr_semantic','raw_value':'sensitive amount text',
                'value':'987654321.00','issues':['RAW_VALUE_NOT_GROUNDED','LOW_OCR_SCORE']}],
        },[{'keys':['amount'],'status':'failed','code':'OCR_REQUEST_FAILED','bbox':[.1,.2,.3,.4]}])
        self.assertEqual(diagnostic['key'],'amount')
        self.assertEqual(diagnostic['candidate_method_counts'],{'ocr_semantic':1})
        self.assertEqual(diagnostic['candidate_issue_counts'],{'LOW_OCR_SCORE':1,'RAW_VALUE_NOT_GROUNDED':1})
        self.assertEqual(diagnostic['regional_attempt_count'],1)
        self.assertEqual(diagnostic['regional_attempt_status_counts'],{'failed':1})
        self.assertEqual(diagnostic['regional_attempt_failure_counts'],{'OCR_REQUEST_FAILED':1})
        self.assertFalse(diagnostic['value_present'])
        self.assertFalse(diagnostic['source_box_valid'])
        serialized=json.dumps(diagnostic,ensure_ascii=False)
        self.assertNotIn('sensitive amount text',serialized)
        self.assertNotIn('987654321.00',serialized)
        self.assertNotIn('bbox',serialized)

    def test_page_quality_diagnostics_omit_business_text(self):
        p=Page(2,1000,500,b"png",[Block("p2b0","account-number-123",[.1,.2,.3,.4],.82,"paddle_http")])
        p.inline_objects=[InlineObject("p2o0","checkbox",[.4,.4,.44,.44],parent_block_id="p2b0")]
        p.inline_object_warnings=["TEXTIN_INLINE_OBJECT_COORDINATES_INVALID"]
        report=page_quality(p)
        self.assertEqual(report["ocr_status"],"completed")
        self.assertEqual(report["score_bins"],{'lt_085':1,'085_to_095':0,'ge_095':0})
        self.assertEqual((report["block_count"],report["recognized_character_count"],report["valid_box_count"]),(1,18,1))
        self.assertNotIn("text",report)
        self.assertEqual(report["checkbox_object_count"],1)
        self.assertEqual(report["checkbox_object_valid_box_count"],1)
        self.assertEqual(report["inline_object_warning_codes"],["TEXTIN_INLINE_OBJECT_COORDINATES_INVALID"])
        self.assertNotIn("account-number-123",json.dumps(report))

    def test_value_source_and_normalized_box(self):
        c=validate_candidate(candidate(),A,[page()],"vision")
        self.assertEqual(c["issues"],[])
        self.assertEqual(c["source"],dict(page=1,bbox=[.1,.2,.5,.25]))
        self.assertEqual(resolve(A,[c])["value"],"123456.78")
    def test_invalid_native_text_box_cannot_be_a_field_location(self):
        p=page();p.blocks[0].bbox=[.9,.2,1.1,.25]
        c=validate_candidate(candidate(),A,[p],"vision")
        self.assertIn("INVALID_EVIDENCE_COORDINATES",c["issues"])
        self.assertIsNone(c["source"])
        self.assertIsNone(resolve(A,[c])["value"])
    def test_missing_bbox_never_invents_source_but_basic_value_still_lands(self):
        # v2.4 采信策略：金额属于基础字段，坐标缺失不再阻断落表；
        # 但依然不得凭空生成坐标，且要留"自动采信"的痕迹。
        p=page();p.blocks[0].bbox=None;p.blocks[0].bbox_issue='EVIDENCE_BBOX_MISSING'
        c=validate_candidate(candidate(),A,[p],"vision")
        result=resolve(A,[c])
        self.assertIn('EVIDENCE_BBOX_MISSING',c['issues'])
        self.assertEqual(c['normalized_value'],'123456.78')
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['value'],'123456.78')
        self.assertEqual(result['adoption_basis'],'auto_basic_field')
        self.assertIsNone(result['source'])
        quality=page_quality(p)
        self.assertEqual((quality['valid_box_count'],quality['missing_box_count']),(0,1))
    def test_review_candidate_keeps_suggestion_separate_from_effective_value(self):
        # 值本身可疑（识别值与原文对不上）时，建议值必须与生效值分开保留。
        borrower=FIELDS['FACILITY_LETTER'][0]
        p=page(text='ABCD有限公司')
        c=validate_candidate(candidate('ABCD有限公司','ABCD有限公司'),borrower,[p],'vision')
        c['issues']=['VALUE_SOURCE_MISMATCH']
        result=resolve(borrower,[c])
        self.assertEqual(result['suggested_value'],'ABCD有限公司')
        self.assertIsNone(result['effective_value'])
        self.assertEqual(result['verification_status'],'needs_review')
        self.assertEqual(result['scope'],{'pages':[1]})
    def test_missing_bbox_and_low_confidence_do_not_block_other_fields(self):
        amount_block=Block('p1b0','123,456.78',None,.99,'paddle_http','EVIDENCE_BBOX_MISSING')
        date_block=Block('p1b1','2026-10-24',[.1,.2,.3,.25],.5,'paddle_http')
        payee_block=Block('p1b2','Example Payee Limited',[.4,.2,.8,.25],.99,'paddle_http')
        class OCR:
            def analyze(self,_page):return [amount_block,date_block,payee_block]
        class Semantic:
            def extract(self,pages,type_code,specs,*,visual):
                state='clear' if visual else 'not_checked'
                return [
                    dict(key='amount',value='123456.78',raw_value='123,456.78',block_ids=['p1b0'],visual_state=state),
                    dict(key='payment_date',value='2026-10-24',raw_value='2026-10-24',block_ids=['p1b1'],visual_state=state),
                    dict(key='payee',value='Example Payee Limited',raw_value='Example Payee Limited',block_ids=['p1b2'],visual_state=state),
                ]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'payment.pdf';path.write_bytes(b'test')
            with patch('app.parsing.pipeline.prepare',return_value=[Page(1,1000,1000,b'png')]):
                cfg=ParserSettings(_env_file=None,regional_retry_pages=0,visual_correction_fields=0)
                doc=ParsingPipeline(cfg,ocr=OCR(),semantic=Semantic()).parse_document(
                    path,'payment.pdf',type_code='PAYMENT_INSTRUCTION')
        fields={field['key']:field for field in doc['fields']}
        self.assertEqual(doc['issues'],[])
        # 金额是基础字段：坐标缺失也直接落表。
        self.assertEqual(fields['amount']['status'],'accepted')
        self.assertEqual(fields['amount']['adoption_basis'],'auto_basic_field')
        # 低 OCR 分数不再拦落表（2026-10-28 口径：先落表，错了靠跨单据比对发现），
        # 但分数本身仍留在候选上供抽查。
        self.assertEqual(fields['payment_date']['status'],'accepted')
        self.assertTrue(any('LOW_OCR_SCORE' in (c.get('issues') or [])
                            for c in fields['payment_date']['candidates']))
        self.assertEqual(fields['payee']['status'],'accepted')
        self.assertEqual(fields['payee']['value'],'Example Payee Limited')
    def test_structured_row_without_bbox_is_returned_for_review(self):
        text='1 Steel coil 1 PCS 10.00 10.00 USD'
        p=Page(1,1000,1000,b'png',[Block('p1b0',text,None,.99,'paddle_http','EVIDENCE_BBOX_MISSING')])
        row={'line_no':'1','description':'Steel coil','quantity':'1','unit':'PCS','unit_price':'10.00',
            'amount':'10.00','currency':'USD','cell_sources':{key:{'raw_value':value,'block_ids':['p1b0']}
                for key,value in {'line_no':'1','description':'Steel coil','quantity':'1','unit':'PCS',
                    'unit_price':'10.00','amount':'10.00','currency':'USD'}.items()}}
        result=validate_record(row,'numbered_invoice_items',[p])
        self.assertEqual(result['status'],'needs_review')
        self.assertIn('CELL_BBOX_MISSING',result['issues'])
        self.assertIsNone(result['cells']['amount']['sources'][0]['bbox'])
    def test_scalar_evidence_across_pages_is_not_collapsed_to_first_page_box(self):
        first=page(1,"123,456")
        second=page(2,".78")
        second.blocks[0].id="p2b0"
        c=validate_candidate(candidate(ids=["p1b0","p2b0"]),A,[first,second],"vision")
        self.assertIn("EVIDENCE_SPANS_MULTIPLE_PAGES",c["issues"])
        self.assertIsNone(c["source"])
        # 基础字段（金额）跨页证据照样落表，但坐标不得被压到第一页。
        landed=resolve(A,[c])
        self.assertEqual(landed['value'],'123456.78')
        self.assertIsNone(landed['source'])
    def test_model_cannot_override_amount(self):
        c=validate_candidate(candidate("999999"),A,[page()],"vision")
        self.assertIn("VALUE_SOURCE_MISMATCH",c["issues"])
        self.assertIsNone(resolve(A,[c])["value"])
    def test_hallucinated_or_cross_page_id_rejected(self):
        c=validate_candidate(candidate(ids=["p2b0"]),A,[page()],"vision")
        self.assertIn("EVIDENCE_MISSING_OR_UNKNOWN",c["issues"])
    def test_no_zero_for_missing(self):
        self.assertIsNone(resolve(A,[])["value"])
        self.assertEqual(resolve(A,[])["status"],"missing")
    def test_selection_symbols_do_not_mean_true_or_false(self):
        selection=spec("disbursement_method","放款方式",visual=True)
        for state in ["unselected","deleted","ambiguous","not_checked"]:
            c=validate_candidate(candidate("银行受托支付","银行受托支付",state),selection,[page(text="银行受托支付")],"vision")
            self.assertIsNone(resolve(selection,[c])["value"])
    def test_text_only_cannot_confirm_checkbox(self):
        s=spec("purpose","用途",visual=True)
        c=validate_candidate(candidate("采购","采购"),s,[page(text="采购")],"ocr_semantic")
        self.assertIn("VISUAL_REVIEW_REQUIRED",c["issues"])
    def test_conflicting_values_not_last_writer_wins(self):
        c1=validate_candidate(candidate(),A,[page()],"vision")
        c2=validate_candidate(candidate("987.65","987.65",ids=["p2b0"]),A,[page(2,"987.65")],"vision")
        result=resolve(A,[c1,c2])
        self.assertEqual(result["status"],"conflict")
        self.assertIsNone(result["value"])

    def test_candidates_keep_independent_page_scopes(self):
        purpose=spec('purpose','用途')
        revolver=dict(normalized_value='purchase of raw materials and other goods',
                      value='purchase of raw materials and other goods',
                      raw_value='purchase of raw materials and other goods',
                      issues=['VISUAL_REVIEW_REQUIRED'], method='ocr_semantic',
                      evidence=[{'page':28,'block_id':'p28b4'}])
        discount=dict(normalized_value='discounting RMB bank acceptance drafts',
                      value='discounting RMB bank acceptance drafts',
                      raw_value='discounting RMB bank acceptance drafts', issues=[],
                      method='vision', evidence=[{'page':34,'block_id':'p34b3'}])
        result=resolve(purpose,[revolver,discount])
        self.assertEqual(result['status'],'conflict')
        self.assertEqual(result['scope']['pages'],[34])
        scopes={tuple(item['pages']) for item in result['candidate_scopes']}
        self.assertEqual(scopes,{(28,),(34,)})
        by_page={tuple(c['scope']['pages']) for c in result['candidates'] if c.get('scope')}
        self.assertEqual(by_page,{(28,),(34,)})

    def test_country_aliases_compare_as_same_value_but_keep_source_suggestion(self):
        country=spec('country_of_departure','启运国')
        c1=dict(normalized_value='Germany',value='Germany',raw_value='Germany',issues=[],method='ocr_semantic',evidence=[{'page':1}])
        c2=dict(normalized_value='德国',value='德国',raw_value='德国',issues=[],method='vision',evidence=[{'page':2},{'page':2}])
        result=resolve(country,[c1,c2])
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['value'],'德国')

    def test_country_real_disagreement_stays_conflict_even_with_ranked_suggestion(self):
        country=spec('country_of_departure','启运国')
        c1=dict(normalized_value='德国',value='德国',raw_value='德国',issues=[],method='ocr_semantic',evidence=[{'page':1}])
        c2=dict(normalized_value='美国',value='美国',raw_value='美国',issues=[],method='vision',evidence=[{'page':2},{'page':2}])
        result=resolve(country,[c1,c2])
        self.assertEqual(result['status'],'conflict')
        self.assertIsNone(result['value'])
        self.assertEqual(result['suggested_value'],'美国')

    def test_korea_republic_of_variants_are_equal_but_plain_korea_is_not(self):
        country=spec('country_of_departure','启运国')
        variants=[
            dict(normalized_value='REPUBLIC OF KOREA',issues=[],method='ocr_semantic',evidence=[{'score':None}]),
            dict(normalized_value='KOREA, REPUBLIC OF',issues=[],method='vision',evidence=[{'score':'bad'}]),
            dict(normalized_value='Korea Republic of',issues=[],method='vision',evidence=[{'score':.99}]),
        ]
        result=resolve(country,variants)
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['suggested_value'],'Korea Republic of')
        conflict=resolve(country,[*variants,dict(normalized_value='Korea',issues=[],method='vision',evidence=[])])
        self.assertEqual(conflict['status'],'conflict')
    def test_low_ocr_score_requires_review(self):
        p=page();p.blocks[0].score=.5
        self.assertIn("LOW_OCR_SCORE",validate_candidate(candidate(),A,[p],"vision")["issues"])

    def test_unresolved_borrower_does_not_clear_clean_facility_amount(self):
        fields=[dict(key='borrower',status='missing',value=None),
                dict(key='facility_amount',status='accepted',value='60000000',
                     effective_value='60000000',suggested_value='60000000',issues=[])]
        apply_facility_applicability(fields)
        amount=fields[1]
        self.assertEqual(amount['status'],'accepted')
        self.assertEqual(amount['value'],'60000000')
        self.assertEqual(amount['effective_value'],'60000000')
        self.assertEqual(amount['suggested_value'],'60000000')
        self.assertIn('BORROWER_FACILITY_APPLICABILITY_UNRESOLVED',amount['issues'])

    def test_cached_textin_unknown_score_can_be_adopted_without_touching_real_conflicts(self):
        field=dict(key='amount',label='金额',data_type='money',required=True,status='needs_review',
                   value=None,suggested_value='440593.46',effective_value=None,issues=['LOW_OCR_SCORE'],
                   candidates=[dict(key='amount',normalized_value='440593.46',value='440593.46',
                       raw_value='440593.46',method='textin_sdk',issues=['LOW_OCR_SCORE'],
                       evidence=[dict(method='textin_sdk',score=0,page=1,bbox=[.1,.1,.2,.2])],
                       source=dict(page=1,bbox=[.1,.1,.2,.2]))])
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[field])
        refresh_cached_decisions(doc)
        self.assertEqual(field['status'],'accepted')
        self.assertEqual(field['value'],'440593.46')
        self.assertEqual(field['effective_value'],'440593.46')
        self.assertEqual(field['issues'],[])

    def test_cached_refresh_keeps_value_and_marks_measurement_unit_gap(self):
        doc=dict(type_code='CUSTOMS_DECLARATION',fields=[
            dict(key='unit_price',label='单价',data_type='decimal',required=False,status='needs_review',
                 value=None,suggested_value='4.9031',effective_value=None,issues=['LOW_OCR_SCORE'],
                 candidates=[dict(normalized_value='4.9031',value='4.9031',method='textin_sdk',issues=['LOW_OCR_SCORE'],
                                  evidence=[dict(method='textin_sdk',score=0,page=1)])]),
            dict(key='price_unit',label='计价单位',data_type='unit',required=False,status='missing',value=None,
                 suggested_value=None,effective_value=None,issues=['NOT_FOUND'],candidates=[]),
        ])
        refresh_cached_decisions(doc)
        field=doc['fields'][0]
        self.assertEqual(field['status'],'accepted')
        self.assertEqual(field['effective_value'],'4.9031')
        self.assertEqual(field['verification_status'],'needs_review')
        self.assertIn('MEASUREMENT_UNIT_UNRESOLVED',field['issues'])

    def test_cached_refresh_restores_scope_for_existing_clean_candidate(self):
        field=dict(key='amount',label='金额',data_type='money',required=True,status='accepted',
                   value='440593.46',suggested_value='440593.46',effective_value='440593.46',issues=[],
                   candidates=[dict(normalized_value='440593.46',value='440593.46',raw_value='440593.46',
                                    method='ocr_semantic',issues=[],
                                    evidence=[dict(method='textin_sdk',score=.91,page=3,bbox=[.1,.1,.2,.2])],
                                    source=dict(page=3,bbox=[.1,.1,.2,.2]))])
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[field])
        refresh_cached_decisions(doc)
        self.assertEqual(field['scope'],{'pages':[3]})
        self.assertEqual(field['candidate_scopes'],[{'pages':[3]}])
        self.assertEqual(field['status'],'accepted')
        self.assertEqual(field['effective_value'],'440593.46')

    def test_cached_payment_date_reuses_debit_value_when_debit_unconfirmed(self):
        # 业务口径（肖瑶 2026-10-29）：付款日期即扣款日期，扣款日期有值就直接复用；
        # 扣款日期本身还在核实，所以付款日期保持 needs_review，但工作值要填上。
        source={'page':1,'bbox':[.8,.04,.93,.06]}
        debit=dict(key='debit_date',status='needs_review',value=None,effective_value=None,
                   suggested_value='2026-10-12',source=source,candidates=[dict(
                       normalized_value='2026-10-12',raw_value='12/10/2026',method='vision',
                       issues=['VALUE_SOURCE_MISMATCH'],source=source,
                       evidence=[dict(page=1,text='12/10/2026',method='textin_sdk',score=.98)])])
        payment=dict(key='payment_date',status='missing',value=None,effective_value=None,
                     suggested_value=None,candidates=[])
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[payment,debit])
        refresh_cached_decisions(doc)
        self.assertEqual(payment['suggested_value'],'2026-10-12')
        self.assertEqual(payment['effective_value'],'2026-10-12')
        self.assertEqual(payment['status'],'needs_review')
        self.assertEqual(payment['method'],'code_mapping')
        self.assertEqual(payment['derived_from'],{'field_key':'debit_date','method':'vision'})
        self.assertEqual(payment['source'],source)
        self.assertEqual(payment['scope'],{'pages':[1]})
        # 派生的值本身没有瑕疵，但扣款日期还没定论：提醒放在字段上，原始瑕疵留在候选里
        self.assertIn('SOURCE_FIELD_UNVERIFIED',payment['issues'])
        self.assertIn('PAYMENT_DATE_DERIVED_FROM_DEBIT',payment['issues'])
        self.assertIn('VALUE_SOURCE_MISMATCH',payment['candidates'][0]['issues'])
        refresh_cached_decisions(doc)
        self.assertEqual(len(payment['candidates']),1)
        # 扣款日期改判并核实清楚后，付款日期跟着变、也跟着采信；
        # 人工改过的付款日期不再被覆盖。
        debit['value']=debit['effective_value']=debit['suggested_value']='2026-10-15'
        debit['status']='accepted'
        debit['verification_status']='accepted'
        debit['issues']=[]
        refresh_cached_decisions(doc)
        self.assertEqual(payment['effective_value'],'2026-10-15')
        self.assertEqual(payment['status'],'accepted')
        payment['value_origin']='human'
        payment['value']=payment['effective_value']=payment['suggested_value']='2026-11-01'
        refresh_cached_decisions(doc)
        self.assertEqual(payment['effective_value'],'2026-11-01')

    def test_cached_payment_currency_uses_labelled_own_amount_row(self):
        import copy
        text=('<table><tr><td>汇款币种及金额</td><td>CNY-Ren</td><td>minbi</td></tr>'
              '<tr><td>相应币种及金额<br>Currency &amp; Amount</td><td>CNY</td><td>440,593.46</td></tr></table>')
        field=dict(key='currency',status='needs_review',value=None,effective_value=None,
                   suggested_value='CNY',candidates=[dict(normalized_value='CNY',raw_value='CNY-Renminbi',
                   method='vision',issues=['RAW_VALUE_NOT_GROUNDED','LOW_OCR_SCORE'],
                   evidence=[dict(block_id='p1b10',page=1,bbox=[.04,.1,.99,.92],text=text,score=0,method='textin_sdk')])])
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[field,
                 dict(key='amount',status='accepted',value='440593.46',effective_value='440593.46',candidates=[])])
        for replacement in ('USD','CNY'):
            with self.subTest(currency=replacement):
                clone=copy.deepcopy(doc)
                clone['fields'][0]['candidates'][0]['normalized_value']=replacement
                clone['fields'][0]['candidates'][0]['evidence'][0]['text']=text.replace('<td>CNY</td>',f'<td>{replacement}</td>')
                refresh_cached_decisions(clone)
                result=clone['fields'][0]
                self.assertEqual(result['effective_value'],replacement)
                self.assertEqual(result['method'],'code_mapping')
                self.assertEqual(result['source'],{'page':1,'bbox':[.04,.1,.99,.92]})
                self.assertEqual(result['scope'],{'pages':[1]})
                refresh_cached_decisions(clone)
                self.assertEqual(len(result['candidates']),2)
        for bad in (text.replace('440,593.46','440,593.45'),
                    text.replace('相应币种及金额<br>Currency &amp; Amount','开户行国家'),
                    text.replace('</table>','<tr><td>Currency &amp; Amount</td><td>USD</td><td>440,593.46</td></tr></table>')):
            clone=copy.deepcopy(doc)
            clone['fields'][0]['candidates'][0]['evidence'][0]['text']=bad
            refresh_cached_decisions(clone)
            self.assertIsNone(clone['fields'][0]['effective_value'])
        clone=copy.deepcopy(doc)
        clone['fields'][0]['candidates'][0]['evidence'][0]['score']=.5
        refresh_cached_decisions(clone)
        self.assertIsNone(clone['fields'][0]['effective_value'])

    def test_cached_payment_date_never_uses_application_date_or_empty_debit(self):
        payment=dict(key='payment_date',status='missing',value=None,suggested_value=None,candidates=[])
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[payment,
                 dict(key='application_date',suggested_value='2026-10-12',candidates=[]),
                 dict(key='debit_date',status='missing',suggested_value=None,candidates=[])])
        refresh_cached_decisions(doc)
        self.assertIsNone(payment['suggested_value'])
        self.assertEqual(payment['status'],'missing')

    def test_refresh_parse_result_keeps_doc_codes_and_reports_delta(self):
        result={'documents':[{'doc_code':'PI-01','type_code':'PAYMENT_INSTRUCTION','fields':[
            dict(key='amount',label='金额',data_type='money',required=True,status='needs_review',value=None,
                 suggested_value='440593.46',effective_value=None,issues=['LOW_OCR_SCORE'],candidates=[
                    dict(normalized_value='440593.46',value='440593.46',method='textin_sdk',issues=['LOW_OCR_SCORE'],
                         evidence=[dict(method='textin_sdk',score=0,page=1)],source={'page':1,'bbox':[.1,.1,.2,.2]})])]}]}
        out=refresh_parse_result(result)
        self.assertEqual(out['documents'][0]['doc_code'],'PI-01')
        self.assertEqual(out['decision_refresh']['after']['accepted'],1)
        self.assertEqual(out['decision_refresh']['adopted'][0]['doc_code'],'PI-01')
        self.assertIsNone(result['documents'][0]['fields'][0]['effective_value'])

    def test_refresh_parse_result_classifies_uncertain_without_value(self):
        out=refresh_parse_result({'documents':[{'doc_code':'D-01','type_code':'PAYMENT_INSTRUCTION','fields':[
            dict(key='purpose',data_type='text',required=False,status='needs_review',value=None,
                 suggested_value=None,effective_value=None,issues=['EVIDENCE_MISSING_OR_UNKNOWN'],candidates=[])]}]})
        pending=out['decision_refresh']['pending']
        self.assertEqual(len(pending['uncertain_without_value']),1)
        self.assertEqual(len(pending['true_missing']),0)
    def test_unknown_filename_is_not_facility_letter(self): self.assertIsNone(guess_type("random.pdf"))

    def test_table_cell_cannot_hide_hallucination_in_valid_row_evidence(self):
        table=spec('line_items','货物明细','rows',visual=True)
        row={'description':'钢卷','amount':'999.00','block_ids':['p1b0']}
        c=validate_candidate(candidate([row],'钢卷'),table,[page(text='钢卷 123.45')],'vision')
        self.assertIn('ROW_CELL_NOT_GROUNDED',c['issues'])
        self.assertIsNone(resolve(table,[c])['value'])

    def test_every_list_member_needs_evidence(self):
        c=validate_candidate(candidate(['USD','CNY'],'USD'),spec('allowed_currencies','币种','list'),[page(text='USD')],'vision')
        self.assertIn('LIST_ITEM_NOT_GROUNDED',c['issues'])

    def test_invalid_visual_state_does_not_crash(self):
        c=validate_candidate(candidate(state={}),A,[page()],'vision')
        self.assertIn('VISUAL_AMBIGUOUS',c['issues'])

    def test_explicit_label_does_not_make_correct_amount_unusable(self):
        c=validate_candidate(candidate('12000000.00','金额：12,000,000.00'),A,[page(text='金额：12,000,000.00')],'vision')
        self.assertEqual(c['issues'],[])

    def test_prose_date_is_exact_and_two_dates_remain_ambiguous(self):
        s=spec('facility_letter_date','授信函日期','date')
        c=validate_candidate(candidate('2026-10-12','于2026年10月12日订立的银行授信函'),s,[page(text='于2026年10月12日订立的银行授信函')],'vision')
        self.assertEqual(c['issues'],[])
        c=validate_candidate(candidate('2026-10-12','2026年10月12日或2026年10月13日'),s,[page(text='2026年10月12日或2026年10月13日')],'vision')
        self.assertIn('VALUE_SOURCE_MISMATCH',c['issues'])


class ProviderTests(unittest.TestCase):
    def test_missing_ocr_endpoint_fails_closed(self):
        with self.assertRaisesRegex(ParseError, "OCR_NOT_CONFIGURED"):
            PaddleHttpProvider(ParserSettings(ocr_base_url="")).analyze(page())

    def test_existing_server_multipart_contract(self):
        def handle(request):
            self.assertEqual(request.url.path,"/analyze")
            self.assertIn(b'name="id"',request.content)
            self.assertIn(b'name="file"',request.content)
            return httpx.Response(200,json={"blocks":[dict(text="123",score=.98,box=[100,200,500,250])]})
        with httpx.Client(transport=httpx.MockTransport(handle)) as client:
            provider=PaddleHttpProvider(ParserSettings(ocr_base_url="http://127.0.0.1:7888"),client)
            self.assertEqual(provider.analyze(page())[0].bbox,[.1,.2,.5,.25])
    def test_empty_ocr_result_is_explicit_no_text(self):
        response=httpx.Response(200,json={"blocks":[dict(text="  ",score=.99,box=[100,200,500,250])]})
        with httpx.Client(transport=httpx.MockTransport(lambda r:response)) as client:
            provider=PaddleHttpProvider(ParserSettings(ocr_base_url="http://127.0.0.1"),client)
            with self.assertRaisesRegex(ParseError,"OCR_NO_TEXT"):
                provider.analyze(page())
    def test_second_page_ocr_box_maps_to_page_scoped_field_evidence(self):
        p=Page(2,1000,500,b"png")
        response=httpx.Response(200,json={"blocks":[dict(text="123,456.78",score=.99,box=[250,100,750,150])]})
        with httpx.Client(transport=httpx.MockTransport(lambda r:response)) as client:
            provider=PaddleHttpProvider(ParserSettings(ocr_base_url="http://127.0.0.1"),client)
            block=provider.analyze(p)[0]
        self.assertEqual(block.id,"p2b0")
        self.assertEqual(block.bbox,[.25,.2,.75,.3])
        candidate=validate_candidate(dict(key="amount",value="123456.78",raw_value="123,456.78",
            visual_state="clear",block_ids=[block.id]),A,[Page(2,p.width,p.height,p.image,[block])],"vision")
        self.assertEqual(candidate["issues"],[])
        self.assertEqual(candidate["source"],dict(page=2,bbox=[.25,.2,.75,.3]))

    def test_textin_sdk_maps_quadrilateral_and_uses_lowest_character_confidence(self):
        class Parse:
            def run(self, *, file, filename, config):
                self.payload=file.read()
                self.filename=filename
                self.config=config
                return SimpleNamespace(elements=[SimpleNamespace(
                    text="金额 123.45",page_number=1,
                    coordinates=[.1,.2,.5,.2,.5,.3,.1,.3],metadata=None,
                    char_details=[{"recognition":{"confidence":.98}},
                        {"recognition":{"confidence":.61}}],
                    objects=[{"type":"checkbox","coordinates":[.6,.2,.65,.2,.65,.25,.6,.25],"text_range":[0,2]}])])
        client=SimpleNamespace(parse=Parse())
        provider=TextInSdkProvider(ParserSettings(_env_file=None,textin_upload_authorized=True),client=client)
        source_page=page()
        block=provider.analyze(source_page)[0]
        self.assertEqual(block.method,"textin_sdk")
        self.assertEqual(block.bbox,[.1,.2,.5,.3])
        self.assertEqual(block.score,.61)
        self.assertEqual(client.parse.payload,b"png")
        self.assertEqual(client.parse.config.config.force_engine,"textin")
        self.assertEqual(client.parse.config.config.engine_params,{"parse_mode":"scan"})
        self.assertTrue(client.parse.config.capabilities.include_char_details)
        self.assertTrue(client.parse.config.capabilities.include_table_structure)
        self.assertTrue(client.parse.config.capabilities.include_inline_objects)
        self.assertEqual(len(source_page.inline_objects),1)
        checkbox=source_page.inline_objects[0]
        self.assertEqual((checkbox.id,checkbox.type,checkbox.bbox),("p1o0","checkbox",[.6,.2,.65,.25]))
        self.assertEqual((checkbox.parent_block_id,checkbox.text_range),("p1b0",[0,2]))

    def test_textin_invalid_checkbox_coordinates_are_reported_without_losing_text(self):
        class Parse:
            def run(self, *, file, filename, config):
                return SimpleNamespace(elements=[SimpleNamespace(
                    text="3 months",page_number=1,coordinates=[.1,.1,.4,.1,.4,.2,.1,.2],
                    metadata=None,char_details=None,
                    objects=[{"type":"checkbox","coordinates":[2,2]}])])
        source_page=page()
        provider=TextInSdkProvider(ParserSettings(_env_file=None,textin_upload_authorized=True),client=SimpleNamespace(parse=Parse()))

        blocks=provider.analyze(source_page)

        self.assertEqual([block.text for block in blocks],["3 months"])
        self.assertEqual(source_page.inline_objects,[])
        self.assertEqual(source_page.inline_object_warnings,["TEXTIN_INLINE_OBJECT_COORDINATES_INVALID"])

    def test_textin_sdk_missing_character_confidence_fails_closed(self):
        class Parse:
            def run(self, *, file, filename, config):
                return SimpleNamespace(elements=[SimpleNamespace(
                    text="123",page_number=None,coordinates=[.1,.1,.4,.1,.4,.2,.1,.2],
                    metadata=None,char_details=None)])
        provider=TextInSdkProvider(ParserSettings(_env_file=None,textin_upload_authorized=True),client=SimpleNamespace(parse=Parse()))
        self.assertIsNone(provider.analyze(page())[0].score)

    def test_textin_scanned_pdf_is_sent_once_as_document(self):
        class Parse:
            def __init__(self):self.calls=[]
            def run(self, *, file, filename, config):
                self.calls.append((file.read(),filename,config))
                return SimpleNamespace(elements=[SimpleNamespace(
                    text=f"page {n}",page_number=n,
                    coordinates=[.1,.1,.4,.1,.4,.2,.1,.2],metadata=None,
                    char_details=[{"recognition":{"confidence":.97}}]) for n in (1,2)])
        client=SimpleNamespace(parse=Parse())
        provider=TextInSdkProvider(ParserSettings(_env_file=None,textin_upload_authorized=True),client=client)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"scan.pdf";path.write_bytes(b"pdf")
            pages=[Page(1,100,100,b"p1"),Page(2,100,100,b"p2")]
            result=provider.analyze_document(path,pages)
        self.assertEqual(len(client.parse.calls),1)
        self.assertEqual(client.parse.calls[0][0],b"pdf")
        self.assertEqual(set(result),{1,2})

    def test_textin_upload_is_fail_closed_before_reading_the_page(self):
        class Parse:
            def run(self, **kwargs):
                raise AssertionError("SDK must not be called without upload authorization")

        provider=TextInSdkProvider(ParserSettings(_env_file=None),client=SimpleNamespace(parse=Parse()))
        with self.assertRaisesRegex(ParseError,"TEXTIN_UPLOAD_NOT_AUTHORIZED"):
            provider.analyze(page())

    def test_textin_failure_falls_back_to_paddle_and_records_safe_diagnostics(self):
        class TextIn:
            def analyze_document(self,path,pages):raise ParseError("TEXTIN_REQUEST_FAILED")
        class Paddle:
            def analyze(self,p):return p.blocks
        p=page()
        router=RoutedOcrProvider(ParserSettings(_env_file=None,ocr_provider="textin"),
            primary=TextIn(),fallback=Paddle())
        result=router.analyze_pages(Path("scan.pdf"),[p])
        self.assertEqual(result[1],p.blocks)
        self.assertEqual(p.ocr_provider_attempts,[
            {"provider":"textin_sdk","status":"failed","code":"TEXTIN_REQUEST_FAILED"},
            {"provider":"paddle_http","status":"completed"},
        ])

    def test_textin_upload_authorization_failure_does_not_fall_back_silently(self):
        class TextIn:
            def analyze_document(self,path,pages):raise ParseError("TEXTIN_UPLOAD_NOT_AUTHORIZED")
        class Paddle:
            def analyze(self,p):raise AssertionError("policy stop must not invoke fallback")
        p=page()
        router=RoutedOcrProvider(ParserSettings(_env_file=None,ocr_provider="textin"),
            primary=TextIn(),fallback=Paddle())
        result=router.analyze_pages(Path("scan.pdf"),[p])
        self.assertEqual(str(result[1]),"TEXTIN_UPLOAD_NOT_AUTHORIZED")
        self.assertEqual(p.ocr_provider_attempts,[
            {"provider":"textin_sdk","status":"failed","code":"TEXTIN_UPLOAD_NOT_AUTHORIZED"},
        ])

    def test_paddle_benchmark_mode_does_not_use_textin_fallback(self):
        class Paddle:
            def analyze(self,p):raise ParseError("OCR_REQUEST_FAILED")
        class ShouldNotRun:
            def analyze(self,p):raise AssertionError("fallback must not run")
        p=page()
        router=RoutedOcrProvider(ParserSettings(_env_file=None,ocr_provider="paddle"),
            primary=Paddle(),fallback=ShouldNotRun())
        result=router.analyze_pages(None,[p])
        self.assertEqual(str(result[1]),"OCR_REQUEST_FAILED")
        self.assertEqual(p.ocr_provider_attempts[0]["provider"],"paddle_http")
    def test_invalid_coordinate_and_nan(self):
        for box in [[0,0,1001,50],[20,30,10,40],[float('nan'),0,10,20]]:
            response=json.dumps(dict(blocks=[dict(text="123",score=.9,box=box)]))
            with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,text=response))) as client:
                block=PaddleHttpProvider(ParserSettings(ocr_base_url="http://127.0.0.1"),client).analyze(page())[0]
            self.assertEqual(block.text,'123')
            self.assertIsNone(block.bbox)
            self.assertEqual(block.bbox_issue,'INVALID_EVIDENCE_COORDINATES')
    def test_missing_bbox_and_invalid_score_preserve_ocr_text(self):
        response=httpx.Response(200,json={'blocks':[
            dict(text='Unlocated amount 123',score=.98),
            dict(text='Low confidence date 2026-10-24',score=1.2,box=[100,200,500,250]),
        ]})
        with httpx.Client(transport=httpx.MockTransport(lambda request:response)) as client:
            blocks=PaddleHttpProvider(ParserSettings(ocr_base_url='http://127.0.0.1'),client).analyze(page())
        self.assertEqual(len(blocks),2)
        self.assertIsNone(blocks[0].bbox)
        self.assertEqual(blocks[0].bbox_issue,'EVIDENCE_BBOX_MISSING')
        self.assertEqual(blocks[1].score,0.0)
        self.assertEqual(blocks[1].bbox,[.1,.2,.5,.25])
    def test_textin_missing_bbox_preserves_text_without_location(self):
        class Parse:
            def run(self,**kwargs):
                return SimpleNamespace(elements=[SimpleNamespace(text='123',page_number=1,
                    coordinates=None,metadata=None,char_details=None,objects=None)])
        provider=TextInSdkProvider(ParserSettings(_env_file=None,textin_upload_authorized=True),
            client=SimpleNamespace(parse=Parse()))
        block=provider.analyze(page())[0]
        self.assertEqual(block.text,'123')
        self.assertIsNone(block.bbox)
        self.assertEqual(block.bbox_issue,'EVIDENCE_BBOX_MISSING')
    def test_http200_error_and_timeout(self):
        for payload in [{"error":"secret provider details"},{"text":"no blocks"}]:
            with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=payload))) as client:
                with self.assertRaisesRegex(ParseError,"OCR_INVALID_RESPONSE"):
                    PaddleHttpProvider(ParserSettings(ocr_base_url="http://127.0.0.1"),client).analyze(page())
    def test_public_http_refused(self):
        with self.assertRaises(ParseError): safe_endpoint("http://101.201.232.81/ocr")
        self.assertEqual(safe_endpoint("https://example.com/v1/"),"https://example.com/v1")
    def test_truncated_semantic_json_rejected(self):
        cfg=ParserSettings(vision_base_url="https://model.example/v1",vision_api_key="test",vision_model="test",vision_image_enabled=True)
        with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json={"choices":[{"finish_reason":"length","message":{"content":"{\"fields\":[]}"}}]}))) as client:
            with self.assertRaisesRegex(ParseError,"TRUNCATED"):
                OpenAICompatibleVisionProvider(cfg,client).extract([page()],"PAYMENT_INSTRUCTION",[A],visual=True)

    def test_semantic_failure_codes_are_precise_and_do_not_leak_provider_text(self):
        cfg=ParserSettings(_env_file=None,vision_base_url='https://model.example/v1',vision_api_key='secret',vision_model='test')
        def timeout(request):
            raise httpx.ReadTimeout('sensitive upstream context',request=request)
        handlers=[(lambda r:httpx.Response(403,text='sensitive upstream context'),'SEMANTIC_HTTP_403'),
                  (timeout,'SEMANTIC_TIMEOUT'),
                  (lambda r:httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':''}}]}),'SEMANTIC_EMPTY_RESPONSE'),
                  (lambda r:httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'invalid json'}}]}),'SEMANTIC_INVALID_RESPONSE')]
        for handler,code in handlers:
            with self.subTest(code=code),httpx.Client(transport=httpx.MockTransport(handler)) as client:
                provider=OpenAICompatibleVisionProvider(cfg,client)
                provider.last_usage={'prompt_tokens':999}
                with self.assertRaisesRegex(ParseError,'^'+code+'$'):
                    provider.extract([page()],'PAYMENT_INSTRUCTION',[A],visual=False)
                self.assertIsNone(provider.last_usage)
                self.assertNotIn('sensitive',str(provider.last_error))

    def test_semantic_provider_uses_openai_compatible_chat_completions_contract(self):
        seen={}
        def handler(request):
            seen["url"]=str(request.url)
            seen["payload"]=json.loads(request.content)
            return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":"{\"fields\":[]}"}}],
                "usage":{"prompt_tokens":123,"completion_tokens":45,"total_tokens":168}})
        cfg=ParserSettings(vision_base_url="https://model.example/compatible-mode/v1",
            vision_api_key="test-key",vision_model="deepseek-v4.1-flash")
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            provider=OpenAICompatibleVisionProvider(cfg,client)
            result=provider.extract([page()],"PAYMENT_INSTRUCTION",[A],visual=False)
        self.assertEqual(result,[])
        self.assertEqual(seen["url"],"https://model.example/compatible-mode/v1/chat/completions")
        self.assertEqual(seen["payload"]["model"],"deepseek-v4.1-flash")
        self.assertTrue(all(item["type"] == "text" for item in seen["payload"]["messages"][1]["content"]))
        self.assertEqual(provider.last_usage,dict(prompt_tokens=123,completion_tokens=45,total_tokens=168))

    def test_semantic_provider_receives_checkbox_location_without_a_state_claim(self):
        seen={}
        def handler(request):
            seen["payload"]=json.loads(request.content)
            return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":"{\"fields\":[]}"}}]})
        cfg=ParserSettings(vision_base_url="https://model.example/v1",vision_api_key="test",vision_model="test",vision_image_enabled=True)
        source_page=page()
        source_page.inline_objects=[InlineObject("p1o0","checkbox",[.6,.2,.65,.25],parent_block_id="p1b0")]
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            OpenAICompatibleVisionProvider(cfg,client).extract([source_page],"PAYMENT_INSTRUCTION",[A],visual=True)

        user_text=seen["payload"]["messages"][1]["content"][0]["text"]
        page_data=json.loads(user_text)["pages"][0]
        self.assertEqual(page_data["checkbox_objects"],[{
            "id":"p1o0","type":"checkbox","bbox":[.6,.2,.65,.25],
            "parent_block_id":"p1b0","text_range":None,
        }])
        self.assertIn("不代表选中状态",seen["payload"]["messages"][0]["content"])

    def test_image_input_requires_explicit_capability_flag(self):
        # 显式关掉，不读本地 .env：本机测试环境可能已获业务授权开启图像核实。
        cfg=ParserSettings(_env_file=None,vision_base_url="https://model.example/v1",
            vision_api_key="test",vision_model="test",vision_image_enabled=False)
        with httpx.Client(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(AssertionError("image request must be blocked")))) as client:
            provider=OpenAICompatibleVisionProvider(cfg,client)
            with self.assertRaisesRegex(ParseError,"VISION_IMAGE_NOT_AUTHORIZED"):
                provider.extract([page()],"PAYMENT_INSTRUCTION",[A],visual=True)
            with self.assertRaisesRegex(ParseError,"VISION_IMAGE_NOT_AUTHORIZED"):
                provider.transcribe_region(page(),A)



class PipelineTests(unittest.TestCase):
    def test_text_mapping_skips_empty_ocr_but_visual_request_still_sends_image(self):
        cfg=ParserSettings(_env_file=None,vision_base_url="https://model.example/v1",
            vision_api_key="test",vision_model="qwen3.8-flash",vision_image_enabled=True)
        requests=[]
        def handler(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200,json={"choices":[{"finish_reason":"stop",
                "message":{"content":"{\"fields\":[]}"}}]})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            semantic=OpenAICompatibleVisionProvider(cfg,client)
            blank=Page(1,1000,1000,b"png",[])
            self.assertEqual(semantic.extract([blank],"PAYMENT_INSTRUCTION",[A],visual=False),[])
            self.assertEqual(semantic.extract([blank],"PAYMENT_INSTRUCTION",[A],visual=True),[])
            self.assertEqual(semantic.extract_records([blank],A,focus_page=1),
                {"records": [], "complete": False})
        self.assertEqual(len(requests),1)
        self.assertEqual(requests[0]["model"],"qwen3.8-flash")
        content=requests[0]["messages"][1]["content"]
        self.assertTrue(json.loads(content[0]["text"])["image_only"])
        self.assertTrue(any(part["type"]=="image_url" for part in content))

    def test_unapproved_image_capability_keeps_text_candidate_pending_without_visual_request(self):
        class OCR:
            def analyze(self, source_page):
                return source_page.blocks

        cfg=ParserSettings(_env_file=None,vision_base_url="https://model.example/v1",
            vision_api_key="test",vision_model="deepseek-v4.1-flash")

        def handler(request):
            payload=json.loads(request.content)
            request_data=json.loads(payload["messages"][1]["content"][0]["text"])
            self.assertFalse(request_data["visual"])
            response=json.dumps({"fields":[{"key":"amount","value":"123456.78",
                "raw_value":"123,456.78","block_ids":["p1b0"],
                "visual_state":"not_checked","reason":"OCR text candidate"}]})
            return httpx.Response(200,json={"choices":[{"finish_reason":"stop",
                "message":{"content":response}}]})

        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"payment.pdf";path.write_bytes(b"test")
            with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                semantic=OpenAICompatibleVisionProvider(cfg,client)
                with patch("app.parsing.pipeline.prepare",return_value=[page()]):
                    doc=ParsingPipeline(cfg,ocr=OCR(),semantic=semantic).parse_document(
                        path,"payment.pdf",type_code="PAYMENT_INSTRUCTION")

        amount=next(field for field in doc["fields"] if field["key"]=="amount")
        self.assertEqual(doc["status"],"needs_review")
        self.assertEqual(amount["value"],"123456.78")
        self.assertEqual(amount["verification_status"],"needs_review")
        self.assertIn("PIXEL_VERIFICATION_REQUIRED",amount["issues"])
        self.assertIn("VISION_IMAGE_NOT_AUTHORIZED",[issue["code"] for issue in doc["issues"]])

    def test_unknown_model_field_key_is_reported_without_logging_content(self):
        class OCR:
            def analyze(self,p): return p.blocks
        class Model:
            def extract(self,pages,tcode,specs,*,visual):
                return [dict(key="unregistered-model-output",value="secret text",raw_value="secret text",
                    block_ids=["p1b0"],visual_state="clear")]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"payment.pdf";path.write_bytes(b"test")
            with patch("app.parsing.pipeline.prepare",return_value=[page()]):
                doc=ParsingPipeline(ParserSettings(),ocr=OCR(),semantic=Model()).parse_document(
                    path,"payment.pdf",type_code="PAYMENT_INSTRUCTION")
        self.assertEqual(doc["status"],"needs_review")
        self.assertIn("SEMANTIC_UNKNOWN_FIELD_KEY",[issue["code"] for issue in doc["issues"]])
        amount=next(item for item in doc["field_diagnostics"] if item["key"]=="amount")
        self.assertEqual(amount["data_type"],"money")
        self.assertEqual(amount["candidate_count"],0)
        self.assertEqual(amount["regional_attempt_count"],0)
        self.assertFalse(amount["value_present"])
        self.assertNotIn("secret text",json.dumps(doc,ensure_ascii=False))

    def test_malformed_model_field_is_reported(self):
        class OCR:
            def analyze(self,p): return p.blocks
        class Model:
            def extract(self,pages,tcode,specs,*,visual): return [None]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"payment.pdf";path.write_bytes(b"test")
            with patch("app.parsing.pipeline.prepare",return_value=[page()]):
                doc=ParsingPipeline(ParserSettings(),ocr=OCR(),semantic=Model()).parse_document(
                    path,"payment.pdf",type_code="PAYMENT_INSTRUCTION")
        self.assertIn("SEMANTIC_INVALID_FIELD",[issue["code"] for issue in doc["issues"]])

    def test_ocr_outage_keeps_candidate_unresolved_and_marks_document_incomplete(self):
        class OCR:
            def analyze(self,p): raise ParseError("OCR_REQUEST_FAILED")
        class Model:
            def extract(self,pages,tcode,specs,*,visual):
                return [candidate()] if not visual else [candidate()]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"payment.pdf";path.write_bytes(b"test")
            with patch("app.parsing.pipeline.prepare",return_value=[page()]):
                doc=ParsingPipeline(ParserSettings(),ocr=OCR(),semantic=Model()).parse_document(path,"payment.pdf")
        amount=next(f for f in doc["fields"] if f["key"]=="amount")
        self.assertEqual(doc["status"],"needs_review")
        self.assertEqual(doc["issues"],[{"page":1,"code":"OCR_REQUEST_FAILED"}])
        self.assertEqual(amount["value"],"123456.78")
        self.assertEqual(amount["verification_status"],"needs_review")
        self.assertIn("DOCUMENT_INCOMPLETE",amount["issues"])

    def test_text_candidate_without_pixel_check_retains_working_value(self):
        class OCR:
            def analyze(self,p): return p.blocks
        class Model:
            def extract(self,pages,tcode,specs,*,visual):
                if visual: raise ParseError("VISION_DOWN")
                return [candidate()]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"payment.pdf";path.write_bytes(b"test")
            with patch("app.parsing.pipeline.prepare",return_value=[page()]):
                doc=ParsingPipeline(ParserSettings(),ocr=OCR(),semantic=Model()).parse_document(path,"payment.pdf")
            amount=next(f for f in doc["fields"] if f["key"]=="amount")
            self.assertEqual(amount["value"],"123456.78")
            self.assertEqual(amount["verification_status"],"needs_review")
            self.assertEqual(doc["status"],"needs_review")
    def test_missing_fields_block_rules_instead_of_becoming_zero(self):
        d=SimpleNamespace(doc_code="DD1",fields={"amount":None,"_parsing":{"unresolved_required":["amount"]}},type_code="DRAWDOWN_INSTRUCTION")
        result=run_all([d])
        # 门禁调整（2026-10-25，架构师会话裁定 A）后不再整体早退：
        # PARSING_READY 降级为**首条 WARN**，业务规则照跑，且取自未核实字段的规则判为未核验。
        # 本用例要守的不变量不变——**未识别的金额不得被当成 0 判通过**。
        self.assertEqual(result[0].rule_id,"PARSING_READY")
        self.assertEqual(result[0].status.value,"warn")
        self.assertGreater(len(result),1,"业务规则必须照跑，不再只有 PARSING_READY")
        self.assertFalse([r for r in result if r.status.value=="pass"],
                         "存在未核实必填字段时，不得有任何规则判通过")


class PaymentInstructionBusinessRuleTests(unittest.TestCase):
    """支付指令的四条业务口径（肖瑶 2026-10-29）。"""

    @staticmethod
    def _field(key, label, data_type, value=None, **extra):
        field=dict(key=key,label=label,data_type=data_type,value=value,effective_value=value,
                   suggested_value=value,status='accepted' if value else 'missing',
                   verification_status='accepted' if value else 'missing',issues=[],
                   candidates=[],value_origin='code')
        field.update(extra)
        return field

    def test_amount_in_words_with_ocr_typo_is_adopted_after_semantic_reconciliation(self):
        words='Four Hundred Forty Thousand Five Hundred Ninety-tnree Renminbi Yuans AND Forty-six Fens Sent in Renminbi Yuan.'
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[
            self._field('amount','金额','money','440593.46'),
            self._field('amount_in_words','金额大写','text',words,value_origin='ai',raw_value=words),
        ])
        apply_derived_field_rules(doc)
        field=doc['fields'][1]
        # tnree 是 three 的 OCR 错字：折合后与 440,593.46 一致，直接采信并回写正确写法
        self.assertEqual(field['status'],'accepted')
        self.assertIn('Ninety-three',field['effective_value'])
        self.assertNotIn('tnree',field['effective_value'])
        self.assertIn('AMOUNT_IN_WORDS_MATCHES',field['issues'])
        self.assertIn('AMOUNT_IN_WORDS_OCR_CORRECTED',field['issues'])
        self.assertEqual(field['raw_value'],words,'原件 OCR 原文必须留在 raw_value 供追溯')

    def test_amount_in_words_mismatch_stays_for_review(self):
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[
            self._field('amount','金额','money','440593.46'),
            self._field('amount_in_words','金额大写','text','Ninety-three Renminbi Yuans'),
        ])
        apply_derived_field_rules(doc)
        field=doc['fields'][1]
        self.assertEqual(field['status'],'needs_review')
        self.assertIn('AMOUNT_IN_WORDS_MISMATCH',field['issues'])

    def test_remitter_account_keeps_hyphens_for_manual_check(self):
        candidate=dict(normalized_value='012345678901',value='012-345678-901',raw_value='012-345678-901',
                       method='ocr_semantic',issues=[],block_ids=['b1'],evidence=[dict(page=1,score=.96)],
                       source=dict(page=1,bbox=[0,0,1,1]))
        field=resolve({s['key']:s for s in FIELDS['PAYMENT_INSTRUCTION']}['payment_account'],[candidate])
        # 落表/展示保留横杠；内部比较仍用去分隔符的值
        self.assertEqual(field['effective_value'],'012-345678-901')
        self.assertEqual(candidate['normalized_value'],'012345678901')

    def test_empty_purpose_offers_a_null_candidate(self):
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[
            self._field('purpose','汇款附言','text',issues=['NO_VALUE']),
        ])
        apply_derived_field_rules(doc)
        apply_derived_field_rules(doc)
        field=doc['fields'][0]
        options=[c for c in field['candidates'] if c.get('absence_option')]
        self.assertEqual(len(options),1,'重复刷新不得叠加"空"候选')
        # 空用 null 表示，不能造一个叫"空"的文本值
        self.assertIsNone(options[0]['value'])
        self.assertIsNone(options[0]['raw_value'])
        self.assertEqual(options[0]['reason'],'原件该栏为空（未填写）')
        # 只作为说明"原件此处为空"的候选，不得被预填成工作值
        self.assertIsNone(field['effective_value'])
        self.assertEqual(field['status'],'missing')

    def test_payment_date_stays_unverified_when_debit_date_is_unverified(self):
        # 扣款日期只是"已落表但还要核实"（候选冲突），付款日期是借来的值，
        # 必须跟着待核实——不能出现来源待核实、派生值却已采信。
        debit=dict(key='debit_date',status='accepted',verification_status='needs_review',
                   value='2026-12-10',effective_value='2026-12-10',suggested_value='2026-12-10',
                   issues=['CONFLICTING_VALUES'],candidates=[])
        payment=dict(key='payment_date',status='missing',value=None,effective_value=None,
                     suggested_value=None,issues=['NOT_FOUND'],candidates=[])
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[payment,debit])
        apply_derived_field_rules(doc)
        self.assertEqual(payment['effective_value'],'2026-12-10','值仍然要先填上')
        self.assertEqual(payment['status'],'needs_review')
        self.assertEqual(payment['verification_status'],'needs_review')
        self.assertIn('SOURCE_FIELD_UNVERIFIED',payment['issues'])
        self.assertIn('PAYMENT_DATE_DERIVED_FROM_DEBIT',payment['issues'])

    def test_existing_payment_date_is_not_overwritten_by_debit_date(self):
        debit=dict(key='debit_date',status='accepted',value='2026-12-10',effective_value='2026-12-10',
                   suggested_value='2026-12-10',candidates=[])
        payment=dict(key='payment_date',status='accepted',value='2026-12-20',effective_value='2026-12-20',
                     suggested_value='2026-12-20',issues=[],candidates=[],value_origin='ai')
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[payment,debit])
        apply_derived_field_rules(doc)
        # 原件里本来就有付款日期：不拿扣款日期去盖它
        self.assertEqual(payment['effective_value'],'2026-12-20')
        self.assertNotIn('PAYMENT_DATE_DERIVED_FROM_DEBIT',payment['issues'])

    def test_payment_date_reuses_debit_date_value(self):
        debit=dict(key='debit_date',status='accepted',value='2026-12-10',effective_value='2026-12-10',
                   suggested_value='2026-12-10',source={'page':1,'bbox':[.8,.04,.93,.06]},
                   candidates=[dict(normalized_value='2026-12-10',raw_value='12/10/2026',method='vision',
                                    issues=[],source={'page':1,'bbox':[.8,.04,.93,.06]},
                                    evidence=[dict(page=1,text='12/10/2026',method='textin_sdk',score=.98)])])
        payment=dict(key='payment_date',status='missing',value=None,effective_value=None,
                     suggested_value=None,issues=['NOT_FOUND'],candidates=[])
        doc=dict(type_code='PAYMENT_INSTRUCTION',fields=[payment,debit])
        apply_derived_field_rules(doc)
        self.assertEqual(payment['effective_value'],'2026-12-10')
        self.assertEqual(payment['status'],'accepted')
        self.assertEqual(payment['method'],'code_mapping')
        self.assertEqual(payment['derived_from'],{'field_key':'debit_date','method':'vision'})
        self.assertIn('PAYMENT_DATE_DERIVED_FROM_DEBIT',payment['issues'])
        apply_derived_field_rules(doc)
        self.assertEqual(len(payment['candidates']),1)


class DrawdownInstructionBusinessRuleTests(unittest.TestCase):
    """提款指令的三条业务口径（肖瑶 2026-10-30）。"""

    ADDRESSEE_LINE='致：AA银行(中国)有限公司上海分行/支行("贷款人")'

    @staticmethod
    def _field(key, label, value=None, **extra):
        field=dict(key=key,label=label,data_type='text',value=value,effective_value=value,
                   suggested_value=value,status='accepted' if value else 'missing',
                   verification_status='accepted' if value else 'missing',issues=[],candidates=[])
        field.update(extra)
        return field

    def _lender_field(self):
        evidence=[dict(block_id='p1b6',page=1,text='致：AA银行(中国)有限公司上海',score=.99),
                  dict(block_id='p1b7',page=1,text='分行/支行("贷款人")',score=.99)]
        return self._field('lender_branch','贷款人分行','上海分行',candidates=[
            dict(key='lender_branch',value='AA银行(中国)有限公司上海分行/支行',
                 normalized_value='AA银行(中国)有限公司上海分行/支行',raw_value=self.ADDRESSEE_LINE,
                 method='ocr_semantic',issues=[],page=1,evidence=evidence,
                 source=dict(page=1,bbox=[.13,.13,.65,.16]))])

    def test_borrower_is_never_taken_from_the_lender_addressee(self):
        # 这张纸是客户写给银行的，抬头括号前是贷款人；借款人是我司一方，不能取它。
        doc=dict(type_code='DRAWDOWN_INSTRUCTION',fields=[
            self._field('borrower','借款人'), self._lender_field()])
        apply_derived_field_rules(doc)
        borrower=doc['fields'][0]
        self.assertIsNone(borrower['value'])
        self.assertNotIn('AA银行',str(borrower['value']))
        # 签章处没读到盖章主体 → 待核实，而不是"确定没有"
        self.assertEqual(borrower['status'],'needs_review')
        self.assertIn('BORROWER_PENDING_SIGNATURE',borrower['issues'])
        self.assertIn('待核实',borrower['reason'])

    def test_borrower_pronominal_value_is_not_landed(self):
        # 模型有时会把正文里的"我司"当值落上去，那只是代词。
        doc=dict(type_code='DRAWDOWN_INSTRUCTION',fields=[
            self._field('borrower','借款人','我司',value_origin='ai')])
        apply_derived_field_rules(doc)
        self.assertIsNone(doc['fields'][0]['value'])

    def test_borrower_comes_from_the_signature_seal(self):
        seal=dict(page=4,text='甲方：上海鼎昌贸易有限公司（盖章）\n日期：2026年10月12日',
                  method='vision',score=.9)
        doc=dict(type_code='DRAWDOWN_INSTRUCTION',fields=[
            self._field('borrower','借款人'),
            self._field('commitment','承诺内容','2. 我司兹此确认…',candidates=[
                dict(key='commitment',value='2. 我司兹此确认…',normalized_value='2. 我司兹此确认…',
                     raw_value='2. 我司兹此确认…',method='vision',issues=[],page=4,
                     evidence=[seal])])])
        apply_derived_field_rules(doc)
        borrower=doc['fields'][0]
        self.assertEqual(borrower['value'],'上海鼎昌贸易有限公司')
        self.assertEqual(borrower['status'],'accepted')
        self.assertIn('BORROWER_FROM_SIGNATURE_SEAL',borrower['issues'])
        apply_derived_field_rules(doc)
        self.assertEqual(len([c for c in borrower['candidates'] if c.get('derived_from')]),1,
                         '重复刷新不得叠加派生候选')

    def test_empty_tranche_offers_a_null_candidate(self):
        doc=dict(type_code='DRAWDOWN_INSTRUCTION',fields=[
            self._field('tranche','拟使用授信段')])
        apply_derived_field_rules(doc)
        apply_derived_field_rules(doc)
        options=[c for c in doc['fields'][0]['candidates'] if c.get('absence_option')]
        self.assertEqual(len(options),1)
        self.assertIsNone(options[0]['value'])
        self.assertEqual(options[0]['reason'],'原件该栏为空（未填写）')

    def _rate_field(self, option_text, lpr_text, spread='另减年利率3%'):
        return self._field('interest_rate','贷款利率',value=None,value_origin='ai',candidates=[
            dict(key='interest_rate',raw_value=option_text,value=None,normalized_value=None,
                 method='ocr_semantic',issues=[],page=1,
                 evidence=[dict(block_id='p1b34',page=1,text=option_text,score=.95)]),
            dict(key='interest_rate',value=lpr_text,raw_value='(iii) '+lpr_text,
                 normalized_value=lpr_text,method='vision',issues=[],page=2,
                 evidence=[dict(block_id='p2b0',page=2,text=lpr_text,score=.98),
                           dict(block_id='p2b22',page=2,text=spread,score=.96)])])

    def test_lpr_tenor_is_settled_across_pages_and_lands_in_business_format(self):
        # (g) 在第1页写"按第（iii）项计算"，(iii) 的 LPR 与期限品种翻到第2页。
        # 原件两个选项都印方框，手写勾号压在 [1] 上把右括号带掉，OCR 读成裸的 1[5]年
        # → 勾的是 1 年期，落表"[1]年期LPR 减年利率3%"。
        doc=dict(type_code='DRAWDOWN_INSTRUCTION',fields=[
            self._rate_field('利率：利率按以下第（iii）项计算：',
                             '(iii) LPR，人民币贷款的期限品种：1[5]年。')])
        apply_derived_field_rules(doc)
        field=doc['fields'][0]
        self.assertEqual(field['value'],'[1]年期LPR 减年利率3%')
        self.assertEqual(field['effective_value'],'[1]年期LPR 减年利率3%')
        self.assertIn('INTEREST_RATE_OPTION_RESOLVED',field['issues'])
        self.assertIn('INTEREST_RATE_SPANS_PAGES',field['issues'])
        self.assertNotIn('NO_VALUE',field['issues'])
        self.assertIn('勾号',field['reason'])
        apply_derived_field_rules(doc)
        self.assertEqual(field['value'],'[1]年期LPR 减年利率3%')

    def test_lpr_tenor_reads_the_opposite_handwriting_side(self):
        # 勾号压在 [5] 上（"[1]5年"）：选的是 5 年期，不能因为 1 带框就反选。
        doc=dict(type_code='DRAWDOWN_INSTRUCTION',fields=[
            self._rate_field('利率：利率按以下第（iii）项计算：',
                             '(iii) LPR，人民币贷款的期限品种：[1]5年。')])
        apply_derived_field_rules(doc)
        self.assertEqual(doc['fields'][0]['value'],'[5]年期LPR 减年利率3%')

    def test_struck_through_tenor_is_the_unselected_one(self):
        # 真的用横线划掉 1（删除线字符），未选的才是 1，选的是 5。
        doc=dict(type_code='DRAWDOWN_INSTRUCTION',fields=[
            self._rate_field('利率：利率按以下第（iii）项计算：',
                             '(iii) LPR，人民币贷款的期限品种：[1]\u0338/[5]年。')])
        apply_derived_field_rules(doc)
        self.assertEqual(doc['fields'][0]['value'],'[5]年期LPR 减年利率3%')

    def test_unsettled_lpr_tenor_is_not_landed(self):
        # 两个期限品种都带方框、没有删除线：定不下来就不落表，原来的写法退成建议值。
        doc=dict(type_code='DRAWDOWN_INSTRUCTION',fields=[
            self._rate_field('利率：利率按以下第（iii）项计算：',
                             '(iii) LPR，人民币贷款的期限品种：[1]/[5]年。')])
        apply_derived_field_rules(doc)
        field=doc['fields'][0]
        self.assertIsNone(field['value'])
        self.assertIsNone(field['effective_value'])
        self.assertEqual(field['status'],'needs_review')
        self.assertIn('INTEREST_RATE_TENOR_UNDETERMINED',field['issues'])

    def test_fixed_rate_choice_is_left_alone(self):
        # 选的是第（i）项固定利率时不套 LPR 口径，避免把印在纸上的 LPR 选项当所选项。
        doc=dict(type_code='DRAWDOWN_INSTRUCTION',fields=[
            self._rate_field('利率：利率按以下第（i）项计算：',
                             '(iii) LPR，人民币贷款的期限品种：[1]\u0338/[5]年。')])
        apply_derived_field_rules(doc)
        field=doc['fields'][0]
        self.assertIsNone(field['value'])
        self.assertNotIn('INTEREST_RATE_OPTION_RESOLVED',field['issues'])


class FacilityLetterSummaryTests(unittest.TestCase):
    """授信函的三处"按序号归纳"（肖瑶 2026-10-30）。

    原件把名单排成"序号 + 英文名（简称）+ 中文名"，OCR 还会把一行折成两三块；
    落表不能把折行原样搬过去，要按序号整理成"(n) 英文名（简称） / 中文名"。
    """

    BORROWER_PAGES=[
        ["Borrower:",
         "(1) ABCD-CHINA HOLDING CORP. (ABCD China)",
         "(ABCD（中国）投资有限公司)",
         "(2) QINGDAO ABCD STAINLESS STEEL CO., LTD. (QPS",
         "(青岛 ABCD不锈钢有限公司)","S)"],
        ["(3) ABCD-TISCO (JILIN) PROCESSING CENTER CO., LTD (AB",
         "CJilin)","（ABCD通钢（吉林）钢材加工有限公司）","Lender:","3"],
    ]

    FACILITY_PAGES=[
        ["Facility/Amount: Combined uncommitted revolving Facilities comprising of the following up to"],
        ["an aggregate Facility amount of USD60,000,000:",
         "(1) Multiple Currency Revolving Loan Facility: USD60,000,000;",
         "(2) Import Facilities: USD60,000,000, which consist of:",
         "(a) Facility for Clean Import Loan: USD60,000,000;",
         "(b) Facility for Reimbursement Finance: USD60,000,000;",
         "(3) Facility for Facility Draft Acceptance: USD60,000,000;",
         "(4) Facility for Facility Draft Discounting: USD60,000,000.",
         "Limit Allocation"],
    ]

    @staticmethod
    def _page(number,texts):
        return Page(number,1000,1000,b"png",
                    [Block(f"p{number}b{index}",text,[.1,.1+index*.02,.9,.12+index*.02],.98,"paddle_http")
                     for index,text in enumerate(texts)])

    @staticmethod
    def _field(key,label,data_type="text"):
        return dict(key=key,label=label,data_type=data_type,value=None,effective_value=None,
                    status="missing",verification_status="missing",issues=[],candidates=[],row_results=[])

    def _document(self):
        fields=[self._field(spec["key"],spec["label"],spec["data_type"])
                for spec in FIELDS["FACILITY_LETTER"]]
        fields.extend([self._field("borrowers","法定借款人清单","rows"),
                       self._field("facility_limits","授信品种及组额度","rows")])
        return dict(type_code="FACILITY_LETTER",fields=fields)

    @staticmethod
    def _by_key(document,key):
        return next(field for field in document["fields"] if field["key"]==key)

    def test_borrowers_are_summarized_in_sequence_not_ocr_lines(self):
        pages=[self._page(5,self.BORROWER_PAGES[0]),self._page(6,self.BORROWER_PAGES[1])]
        doc=self._document()
        apply_derived_field_rules(doc,pages)
        field=self._by_key(doc,"borrower")
        self.assertEqual(field["value"].splitlines(),[
            "(1) ABCD-CHINA HOLDING CORP.（ABCD China） / ABCD（中国）投资有限公司",
            "(2) QINGDAO ABCD STAINLESS STEEL CO., LTD.（QPSS） / 青岛ABCD不锈钢有限公司",
            "(3) ABCD-TISCO (JILIN) PROCESSING CENTER CO., LTD（ABCJilin） / ABCD通钢（吉林）钢材加工有限公司",
        ])
        self.assertEqual(field["status"],"accepted")
        self.assertIn("BORROWER_REGISTER_SUMMARIZED",field["issues"])
        # 两个候选：整册名单 + "首个…等N家"。
        self.assertEqual([c["candidate_id"] for c in field["candidates"]],
                         ["borrower-register:all","borrower-register:first"])
        self.assertTrue(field["candidates"][1]["value"].endswith("等3家"))

    def test_borrower_register_rows_keep_name_short_name_and_local_name(self):
        pages=[self._page(5,self.BORROWER_PAGES[0]),self._page(6,self.BORROWER_PAGES[1])]
        doc=self._document()
        apply_derived_field_rules(doc,pages)
        rows=self._by_key(doc,"borrowers")
        self.assertEqual([row["value"]["name"] for row in rows["row_results"]],[
            "ABCD-CHINA HOLDING CORP.","QINGDAO ABCD STAINLESS STEEL CO., LTD.",
            "ABCD-TISCO (JILIN) PROCESSING CENTER CO., LTD"])
        self.assertEqual([row["value"].get("short_name") for row in rows["row_results"]],
                         ["ABCD China","QPSS","ABCJilin"])
        self.assertEqual(rows["row_results"][0]["value"]["name_local"],"ABCD（中国）投资有限公司")
        self.assertEqual(rows["status"],"accepted")

    def test_facility_tranches_are_summarized_with_subitems(self):
        pages=[self._page(7,self.FACILITY_PAGES[0]),self._page(8,self.FACILITY_PAGES[1])]
        doc=self._document()
        apply_derived_field_rules(doc,pages)
        field=self._by_key(doc,"tranches")
        # (1)~(4) 逐条列；(2) 下面的 (a)(b) 用 2(a)/2(b) 接着列，不丢子品种。
        self.assertEqual([row["value"]["printed_no"] for row in field["row_results"]],
                         ["1","2","2(a)","2(b)","3","4"])
        self.assertEqual([row["value"]["name"] for row in field["row_results"]],[
            "Multiple Currency Revolving Loan Facility","Import Facilities",
            "Facility for Clean Import Loan","Facility for Reimbursement Finance",
            "Facility for Facility Draft Acceptance","Facility for Facility Draft Discounting"])
        self.assertEqual({row["value"]["facility_amount"] for row in field["row_results"]},{"60000000"})
        self.assertEqual({row["value"]["currency"] for row in field["row_results"]},{"USD"})
        # (1)~(4) 要一一罗列，(2) 下面的 (a)(b) 缩进列出，不能只丢一行 OCR。
        self.assertIn("合计授信额度：USD60,000,000",field["reason"])
        self.assertIn("(2) Import Facilities：USD60,000,000",field["reason"])
        self.assertIn("（a）",field["reason"].replace("(a)","（a）"))
        self.assertNotIn("USD60,000,000.",field["reason"])

    def test_facility_tranches_keep_the_model_clauses(self):
        # 模型逐段读到的用途/期限挂回同一行，但金额一律用正文段里的额度。
        pages=[self._page(7,self.FACILITY_PAGES[0]),self._page(8,self.FACILITY_PAGES[1])]
        doc=self._document()
        tranches=self._by_key(doc,"tranches")
        tranches["row_results"]=[dict(value=dict(name="Import Facilities",purpose="Finance working capital",
                                                term="1, 3 or 6 months",amount="40000000.00",currency="USD"),
                                      status="accepted",issues=[],cells={},focus_page=None,
                                      block_ids=[],raw_values={})]
        apply_derived_field_rules(doc,pages)
        row=tranches["row_results"][1]["value"]
        self.assertEqual(row["name"],"Import Facilities")
        self.assertEqual(row["purpose"],"Finance working capital")
        self.assertEqual(row["term"],"1, 3 or 6 months")
        self.assertEqual(row["facility_amount"],"60000000")
        self.assertNotIn("amount",row)

    def test_facility_limits_keep_disagreeing_rows(self):
        # 字段口径是「保留正文与表格不一致的各行」：分配表里 40,000,000 那一行不能被覆盖掉。
        pages=[self._page(7,self.FACILITY_PAGES[0]),self._page(8,self.FACILITY_PAGES[1])]
        doc=self._document()
        limits=self._by_key(doc,"facility_limits")
        limits["row_results"]=[
            dict(value=dict(facility_name="aggregate Facility amount",amount="60000000",currency="USD"),
                 status="accepted",issues=[],cells={},focus_page=None,block_ids=[],raw_values={}),
            dict(value=dict(facility_name="Facility for Facility Draft Acceptance",amount="40000000",currency="USD"),
                 status="accepted",issues=[],cells={},focus_page=None,block_ids=[],raw_values={})]
        apply_derived_field_rules(doc,pages)
        rows={row["value"]["facility_name"]:row["value"] for row in limits["row_results"]}
        self.assertEqual(rows["Facility for Facility Draft Acceptance"]["amount"],"40000000")
        self.assertEqual(rows["Multiple Currency Revolving Loan Facility"]["amount"],"60000000")
        self.assertEqual(len(limits["row_results"]),5)  # 原有 2 行 + 补进来的 3 个品种

    def test_facility_limits_carry_the_aggregate_total(self):
        pages=[self._page(7,self.FACILITY_PAGES[0]),self._page(8,self.FACILITY_PAGES[1])]
        doc=self._document()
        apply_derived_field_rules(doc,pages)
        field=self._by_key(doc,"facility_limits")
        names=[row["value"].get("facility_name") for row in field["row_results"]]
        self.assertEqual(names[0],"合计授信额度")
        self.assertEqual(names[1],"Multiple Currency Revolving Loan Facility")
        self.assertEqual(len(names),5)
        self.assertEqual(field["row_results"][0]["value"]["amount"],"60000000")
        self.assertEqual(field["row_results"][0]["value"]["currency"],"USD")

    def test_truncated_company_suffix_is_flagged_not_patched(self):
        # 原件把 LTD 印成「CO., LT (ABCD」+「D. GDAS)」：照印不补字，但整栏置待核实。
        pages=[self._page(5,["Borrower:",
                             "(1) ABCD-CHINA HOLDING CORP. (ABCD China)",
                             "(ABCD（中国）投资有限公司)",
                             "(2) ABCD GUANGDONG AUTOMOTIVE STEEL CO., LT (ABCD",
                             "D. GDAS)","（广东ABCD汽车板有限公司）","Lender:"])]
        doc=self._document()
        apply_derived_field_rules(doc,pages)
        field=self._by_key(doc,"borrower")
        self.assertIn("（ABCDD. GDAS）",field["value"])
        self.assertNotIn("CO., LTD",field["value"])
        self.assertEqual(field["status"],"needs_review")
        self.assertIn("BORROWER_NAME_TRUNCATED_IN_SOURCE",field["issues"])
        self.assertIn("疑为「LTD」",field["reason"])
        rows=self._by_key(doc,"borrowers")
        self.assertEqual(rows["status"],"needs_review")
        self.assertEqual([row["status"] for row in rows["row_results"]],["accepted","needs_review"])
        self.assertIn("BORROWER_NAME_TRUNCATED_IN_SOURCE",rows["row_results"][1]["issues"])

    def test_summary_is_idempotent_and_skipped_without_pages(self):
        pages=[self._page(5,self.BORROWER_PAGES[0]),self._page(6,self.BORROWER_PAGES[1])]
        doc=self._document()
        apply_derived_field_rules(doc,pages)
        first=self._by_key(doc,"borrower")["value"]
        apply_derived_field_rules(doc,pages)
        self.assertEqual(self._by_key(doc,"borrower")["value"],first)
        # 缓存命中时没有 OCR 块：不能把已经落好的值改回去。
        apply_derived_field_rules(doc)
        self.assertEqual(self._by_key(doc,"borrower")["value"],first)


    def test_facility_field_keeps_only_the_original_catch_all(self):
        # 四个品种并列时「授信品种」只落原文总称；各品种的名称与额度在 tranches / facility_limits 里。
        pages=[self._page(7,self.FACILITY_PAGES[0]),self._page(8,self.FACILITY_PAGES[1])]
        doc=self._document()
        field=self._by_key(doc,"facility")
        field["value"]=("Combined uncommitted revolving facilities up to an aggregate Facility amount of "
                        "USD60,000,000, comprising: (1) Multiple Currency Revolving Loan Facility (USD60,000,000); "
                        "(2) Import Facilities (USD60,000,000), consisting of (a) Facility for Clean Import Loan "
                        "(USD60,000,000) and (b) Facility for Reimbursement Finance (USD60,000,000); "
                        "(3) Facility for Facility Draft Acceptance (USD60,000,000); "
                        "(4) Facility for Facility Draft Discounting (USD60,000,000)")
        field["status"]="accepted"; field["verification_status"]="accepted"
        apply_derived_field_rules(doc,pages)
        field=self._by_key(doc,"facility")
        # 总称照原件的写法（原件是大写 Facilities），不替它改大小写。
        self.assertEqual(field["value"],"Combined uncommitted revolving Facilities")
        self.assertIn("FACILITY_HEADLINE_SUMMARIZED",field["issues"])
        self.assertIn("4 个并列品种",field["reason"])
        # 整段原文留在 raw_value，改的只是给人看的值。
        self.assertTrue(field["raw_value"].startswith("Combined uncommitted revolving facilities up to"))

    def test_facility_field_untouched_for_a_single_tranche(self):
        pages=[self._page(7,["Facility/Amount: Multiple Currency Revolving Loan Facility up to USD60,000,000:"]),
               self._page(8,["(1) Multiple Currency Revolving Loan Facility: USD60,000,000;","Limit Allocation"])]
        doc=self._document()
        field=self._by_key(doc,"facility")
        field["value"]="Multiple Currency Revolving Loan Facility"
        field["status"]="accepted"
        apply_derived_field_rules(doc,pages)
        field=self._by_key(doc,"facility")
        self.assertEqual(field["value"],"Multiple Currency Revolving Loan Facility")
        self.assertNotIn("FACILITY_HEADLINE_SUMMARIZED",field["issues"])

    def test_facility_field_flags_review_when_no_catch_all_is_printed(self):
        # 原件从金额起头、没有总称：不替它编名字，原样留着置待核实。
        pages=[self._page(7,["Facility/Amount: an aggregate Facility amount of USD60,000,000:"]),
               self._page(8,["(1) Multiple Currency Revolving Loan Facility: USD60,000,000;",
                             "(2) Import Facilities: USD60,000,000;","Limit Allocation"])]
        doc=self._document()
        field=self._by_key(doc,"facility")
        field["value"]=("an aggregate Facility amount of USD60,000,000: (1) Multiple Currency Revolving "
                        "Loan Facility; (2) Import Facilities")
        field["status"]="accepted"
        apply_derived_field_rules(doc,pages)
        field=self._by_key(doc,"facility")
        self.assertTrue(field["value"].startswith("an aggregate Facility amount"))
        self.assertEqual(field["status"],"needs_review")
        self.assertIn("FACILITY_HEADLINE_UNRESOLVED",field["issues"])

    def test_facility_headline_survives_field_resolution_and_repeats(self):
        # 字段解算会把这一格重新写成整段说明；解算后的重跑（没有 pages）也要收口，且反复跑结果不变。
        doc=self._document()
        tranches=self._by_key(doc,"tranches")
        tranches["row_results"]=[dict(value=dict(printed_no=str(number),name="X"),status="accepted",
                                      issues=[],cells={},focus_page=None,block_ids=[],raw_values={})
                                 for number in (1,2,3)]
        field=self._by_key(doc,"facility")
        field["value"]=("Combined uncommitted revolving facilities up to an aggregate Facility amount of "
                        "USD60,000,000, comprising: (1) A (USD60,000,000); (2) B (USD60,000,000); "
                        "(3) C (USD60,000,000)")
        field["status"]="accepted"
        apply_derived_field_rules(doc)
        self.assertEqual(self._by_key(doc,"facility")["value"],"Combined uncommitted revolving facilities")
        apply_derived_field_rules(doc)
        again=self._by_key(doc,"facility")
        self.assertEqual(again["value"],"Combined uncommitted revolving facilities")
        self.assertEqual(again["issues"].count("FACILITY_HEADLINE_SUMMARIZED"),1)

class FolAllocationTableTests(unittest.TestCase):
    """分配表按版面坐标重建（授信函 p7-p8「Limit Allocation among Borrowers」）。"""

    COLUMNS=dict(top=446.0,amount=279.8,alloc=346.2)

    @staticmethod
    def _word(text,x0,top,x1=None):
        return dict(text=text,x0=x0,x1=x1 if x1 is not None else x0+6*len(text),
                    top=top,bottom=top+9)

    def _header(self):
        return [self._word("Facility",184.4,430.8),self._word("Name",220.9,430.8),
                self._word("Facility",279.8,431.0),self._word("Allocation",346.2,430.8),
                self._word("among",395.5,430.8),self._word("Borrowers",428.2,430.8),
                self._word("Amount",279.8,443.4)]

    def test_columns_come_from_the_header_not_the_body_text(self):
        # 正文里也有「Limit Allocation among Borrowers：」这样的栏名行，不能拿它当表头。
        from app.parsing.fol_tables import _columns
        words=[self._word("Limit",95.5,332.8),self._word("Allocation",122.5,332.8)]+self._header()
        columns=_columns(words)
        self.assertEqual(columns["amount"],279.8)
        self.assertEqual(columns["alloc"],346.2)

    def test_wrapped_borrower_name_stays_one_row(self):
        from app.parsing.fol_tables import _page_rows
        words=[
            self._word("Multiple",184.1,456.4),self._word("Currency",224.9,468.6),
            self._word("Facility",184.1,480.8),
            self._word("USD",278.0,456.2),self._word("60,000,000",278.0,468.7),
            # 三行分配：第一行名称折成 "ABC"+"D"+"Chin"+"a"，第三行折成 "Chongqing"+"ABCD"
            self._word("ABC",346.2,457.4,368.9),self._word("D",368.9,457.4,376.8),
            self._word("Chin",379.5,456.4,401.0),self._word("a",401.0,456.4,405.9),
            self._word("USD40,000,000",439.1,455.8,500.9),
            self._word("QPSS",346.2,469.1,372.5),self._word("USD10,000,000",439.1,468.9,500.9),
            self._word("Chongqing",346.5,545.6,395.6),self._word("USD20,000,000",439.1,552.9,500.9),
            self._word("ABCD",346.5,558.6,377.2),
        ]
        rows,_carry=_page_rows(words,self.COLUMNS,446.0)
        self.assertEqual([row["borrower_short"] for row in rows],
                         ["ABCD China","QPSS","Chongqing ABCD"])
        self.assertEqual([row["amount"] for row in rows],
                         ["40000000","10000000","20000000"])
        self.assertEqual({row["facility_name"] for row in rows},
                         {"Multiple Currency Facility"})
        self.assertEqual(rows[0]["facility_amount"],"60000000")

    def test_unreadable_amount_leaves_the_cell_empty(self):
        from app.parsing.fol_tables import _page_rows
        words=[
            self._word("Import",184.0,456.0),self._word("USD",278.0,456.0),
            self._word("60,000,000",278.0,468.0),
            self._word("POS-Tianjin",346.0,457.0),self._word("USD5,000,000",439.0,456.0),
            # 这一行的金额被 OCR 读成 `USD]0,000,000`，认不出来
            self._word("POS-QD",346.0,470.0),self._word("USD]0,000,000",439.0,469.0),
            self._word("ABCD Jilin",346.0,483.0),self._word("USD7,000,000",439.0,482.0),
        ]
        rows,_carry=_page_rows(words,self.COLUMNS,446.0)
        self.assertEqual([row["borrower_short"] for row in rows],["POS-Tianjin","POS-QD","ABCD Jilin"])
        self.assertIsNone(rows[1]["amount"])
        self.assertTrue(rows[1].get("amount_unreadable"))
        self.assertEqual(rows[2]["amount"],"7000000")

    def test_two_row_merged_by_ocr_is_split_with_the_borrower_register(self):
        from app.parsing.fol_tables import _resolve_names
        aliases=["POS-Tianjin","POS-QD","Chongqing ABCD"]
        rows=[dict(borrower_short="POS-Tianjin POS-QD",amount="5000000",currency="USD"),
              dict(borrower_short="Chongqing",amount=None,currency=None),
              dict(borrower_short="ABCD",amount="20000000",currency="USD")]
        resolved=_resolve_names(rows,aliases)
        self.assertEqual([row["borrower_short"] for row in resolved],
                         ["POS-Tianjin","POS-QD","Chongqing ABCD"])
        self.assertEqual([row["amount"] for row in resolved],["5000000",None,"20000000"])

    def test_field_is_rebuilt_with_full_names(self):
        from unittest.mock import patch
        from app.parsing.pipeline import _apply_native_allocations
        fields=[dict(key="borrowers",label="法定借款人清单",data_type="rows",value=None,
                     row_results=[dict(value=dict(name="QINGDAO ABCD STAINLESS STEEL CO., LTD.",
                                                  short_name="QPSS",name_local="青岛ABCD不锈钢有限公司"))]),
                dict(key="borrower_allocations",label="借款人授信分配",data_type="rows",value=None,
                     effective_value=None,status="needs_review",verification_status="needs_review",
                     issues=["STRUCTURE_PAGE_INCOMPLETE"],candidates=[],row_results=[])]
        payload=dict(status="detected",rows=[
            dict(facility_name="Import Facilities",borrower_short="QPSS",amount="10000000",currency="USD"),
            dict(facility_name="Import Facilities",borrower_short="POS-QD",amount=None,currency=None,
                 amount_unreadable=True)],issues=[])
        with patch("app.parsing.fol_tables.native_allocation_rows",return_value=payload):
            # 行数不足 3 时不动原值（避免半张表覆盖掉模型的完整结果）
            _apply_native_allocations(fields,"ignored.pdf")
        self.assertEqual(fields[1]["row_results"],[])
        payload["rows"].append(dict(facility_name="Import Facilities",borrower_short="ZPSS",
                                    amount="15000000",currency="USD"))
        with patch("app.parsing.fol_tables.native_allocation_rows",return_value=payload):
            _apply_native_allocations(fields,"ignored.pdf")
        field=fields[1]
        self.assertEqual(len(field["row_results"]),3)
        self.assertEqual(field["row_results"][0]["value"]["borrower_name"],
                         "QINGDAO ABCD STAINLESS STEEL CO., LTD.（QPSS）")
        self.assertEqual(field["row_results"][0]["value"]["amount"],"10000000")
        self.assertEqual(field["status"],"needs_review")   # 有一行金额读坏
        self.assertEqual(field["row_results"][1]["status"],"needs_review")
        self.assertNotIn("amount",field["row_results"][1]["value"])
        self.assertEqual(field["issues"],["ALLOCATION_TABLE_REBUILT","ALLOCATION_AMOUNT_UNREADABLE"])


if __name__=="__main__": unittest.main()
