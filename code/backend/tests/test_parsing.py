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
from app.parsing.pipeline import ParsingPipeline, apply_facility_applicability, field_quality, page_quality, refresh_cached_decisions, refresh_parse_result, resolve, validate_candidate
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
    def test_missing_bbox_keeps_candidate_for_review_without_inventing_source(self):
        p=page();p.blocks[0].bbox=None;p.blocks[0].bbox_issue='EVIDENCE_BBOX_MISSING'
        c=validate_candidate(candidate(),A,[p],"vision")
        result=resolve(A,[c])
        self.assertIn('EVIDENCE_BBOX_MISSING',c['issues'])
        self.assertEqual(c['normalized_value'],'123456.78')
        self.assertEqual(result['status'],'needs_review')
        self.assertIsNone(result['value'])
        self.assertIsNone(result['source'])
        quality=page_quality(p)
        self.assertEqual((quality['valid_box_count'],quality['missing_box_count']),(0,1))
    def test_review_candidate_keeps_suggestion_separate_from_effective_value(self):
        p=page();p.blocks[0].bbox=None;p.blocks[0].bbox_issue='EVIDENCE_BBOX_MISSING'
        c=validate_candidate(candidate(),A,[p],'vision')
        result=resolve(A,[c])
        self.assertEqual(result['suggested_value'],'123456.78')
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
        self.assertEqual(fields['amount']['status'],'needs_review')
        self.assertIn('EVIDENCE_BBOX_MISSING',fields['amount']['issues'])
        self.assertEqual(fields['payment_date']['status'],'needs_review')
        self.assertIn('LOW_OCR_SCORE',fields['payment_date']['issues'])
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
        self.assertIsNone(resolve(A,[c])["value"])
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

    def test_cached_refresh_reapplies_measurement_unit_gate(self):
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
        self.assertEqual(field['status'],'needs_review')
        self.assertIsNone(field['effective_value'])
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

    def test_high_score_literal_is_working_value_without_erasing_review_state(self):
        import copy
        candidate=dict(normalized_value='EFG Ltd',raw_value='EFG Ltd',value='EFG Ltd',
                       method='ocr_semantic',issues=['LOW_OCR_SCORE'],confidence=1,
                       evidence=[dict(block_id='low',page=1,bbox=[.1,.1,.3,.2],score=.5,text='EFG Ltd as seller',method='textin_sdk'),
                                 dict(block_id='high',page=1,bbox=[.1,.8,.3,.9],score=.994,text='EFG Ltd',method='textin_sdk')])
        result=resolve(spec('seller','卖方'),[candidate])
        self.assertEqual(result['effective_value'],'EFG Ltd')
        self.assertEqual(result['verification_status'],'needs_review')
        self.assertEqual(result['source']['bbox'],[.1,.8,.3,.9])
        self.assertEqual(len(result['candidates']),2)
        self.assertEqual(result['candidates'][0]['issues'],['LOW_OCR_SCORE'])
        self.assertEqual(result['confidence'],.994)
        self.assertEqual(result['confidence_source'],'ocr_block')
        self.assertEqual(result['adoption_threshold'],.9)
        for score in (.899,0,None,float('nan'),True):
            bad=copy.deepcopy(candidate);bad['evidence'][1]['score']=score
            self.assertIsNone(resolve(spec('seller','卖方'),[bad])['effective_value'])
        for issue in ('VALUE_SOURCE_MISMATCH','VISUAL_REVIEW_REQUIRED','PIXEL_VERIFICATION_REQUIRED'):
            bad=copy.deepcopy(candidate);bad['issues'].append(issue)
            self.assertIsNone(resolve(spec('seller','卖方'),[bad])['effective_value'])
        other=dict(normalized_value='Other Ltd',value='Other Ltd',raw_value='Other Ltd',issues=[],method='vision',evidence=[])
        self.assertEqual(resolve(spec('seller','卖方'),[candidate,other])['status'],'conflict')
        doc=dict(type_code='COMMERCIAL_CONTRACT',fields=[dict(key='seller',status='needs_review',
                 value=None,effective_value=None,suggested_value='EFG Ltd',candidates=[candidate])])
        refresh_cached_decisions(doc);refresh_cached_decisions(doc)
        self.assertEqual(doc['fields'][0]['effective_value'],'EFG Ltd')
        self.assertEqual(doc['fields'][0]['verification_status'],'needs_review')
        self.assertEqual(len(doc['fields'][0]['candidates']),2)
        missing=copy.deepcopy(candidate)
        missing['issues']=['EVIDENCE_BBOX_MISSING']
        missing['evidence'][1]['bbox']=None
        result=resolve(spec('seller','卖方'),[missing])
        self.assertEqual(result['effective_value'],'EFG Ltd')
        self.assertEqual(result['location_status'],'unavailable')
        self.assertIsNone(result['source']['bbox'])
        self.assertIn('EVIDENCE_BBOX_MISSING',result['verification_issues'])
        ai=copy.deepcopy(candidate)
        ai['evidence'][1]['method']='vision'
        self.assertIsNone(resolve(spec('seller','卖方'),[ai])['effective_value'])
        with patch.dict('os.environ',{'PARSER_AUTO_ADOPT_THRESHOLD':'0.999'}):
            self.assertIsNone(resolve(spec('seller','卖方'),[candidate])['effective_value'])

    def test_cached_payment_date_maps_debit_suggestion_without_confirming_it(self):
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
        self.assertIsNone(payment['effective_value'])
        self.assertEqual(payment['status'],'needs_review')
        self.assertEqual(payment['method'],'code_mapping')
        self.assertEqual(payment['derived_from'],{'field_key':'debit_date','method':'vision'})
        self.assertEqual(payment['source'],source)
        self.assertEqual(payment['scope'],{'pages':[1]})
        self.assertIn('VALUE_SOURCE_MISMATCH',payment['issues'])
        refresh_cached_decisions(doc)
        self.assertEqual(len(payment['candidates']),1)
        payment['suggested_value']='2026-11-01'
        refresh_cached_decisions(doc)
        self.assertEqual(payment['suggested_value'],'2026-11-01')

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
        cfg=ParserSettings(vision_base_url="https://model.example/v1",vision_api_key="test",vision_model="test")
        with httpx.Client(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(AssertionError("image request must be blocked")))) as client:
            provider=OpenAICompatibleVisionProvider(cfg,client)
            with self.assertRaisesRegex(ParseError,"VISION_IMAGE_NOT_AUTHORIZED"):
                provider.extract([page()],"PAYMENT_INSTRUCTION",[A],visual=True)
            with self.assertRaisesRegex(ParseError,"VISION_IMAGE_NOT_AUTHORIZED"):
                provider.transcribe_region(page(),A)



class PipelineTests(unittest.TestCase):
    def test_semantic_provider_skips_calls_without_ocr_evidence(self):
        cfg=ParserSettings(_env_file=None,vision_base_url="https://model.example/v1",
            vision_api_key="test",vision_model="deepseek-v4.1-flash",vision_image_enabled=True)
        requests=[]
        with httpx.Client(transport=httpx.MockTransport(lambda request: requests.append(request))) as client:
            semantic=OpenAICompatibleVisionProvider(cfg,client)
            blank=Page(1,1000,1000,b"png",[])
            self.assertEqual(semantic.extract([blank],"PAYMENT_INSTRUCTION",[A],visual=False),[])
            self.assertEqual(semantic.extract([blank],"PAYMENT_INSTRUCTION",[A],visual=True),[])
            self.assertEqual(semantic.extract_records([blank],A,focus_page=1),
                {"records": [], "complete": False})
        self.assertEqual(requests,[])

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
        self.assertIsNone(amount["value"])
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
        self.assertIsNone(amount["value"])
        self.assertIn("DOCUMENT_INCOMPLETE",amount["issues"])

    def test_text_candidate_without_pixel_check_never_auto_accepted(self):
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
            self.assertIsNone(amount["value"])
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


if __name__=="__main__": unittest.main()
