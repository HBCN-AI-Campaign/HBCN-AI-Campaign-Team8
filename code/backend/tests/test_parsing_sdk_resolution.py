"""Offline SDK contract tests. No OCR, network, database or business adapter.

Expectations updated 2026-10-27: the earlier version of this file asserted the *old gate*
semantics — that only the few fields carrying issues were sent to the SDK, and that the field list
stayed exactly as extracted. Consensus 2026-10-26 §二.2 replaces that: every frozen field that is not
an explicit code mapping goes to the SDK for selection, and unresolved keys are instantiated with an
explicit state instead of being silently absent. A stub answering only some items therefore now
produces explicit per-item diagnostics for the rest, and that must not disturb the answered ones.
Only test expectations changed here; no production behaviour was moved to make them pass.
"""
from copy import deepcopy
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from app.parsing.pipeline import ParsingPipeline, resolve_parse_fields, refresh_parse_result
from app.parsing.config import ParserSettings
from app.parsing.rule_fields import project_rule_fields

PAYMENT_FIELD_KEYS = (
    'currency','amount','amount_in_words','payee','payee_account','payment_account',
    'remitter_name','payee_bank_country','payment_date','purpose','payee_bank_code',
    'payee_bank_name','application_date','debit_date','transaction_remark',
)


def receipt():
    return {'parse_run_id':'parse-1','task_id':17,'task_version':3,'documents':[
        {'doc_code':'PAY1','type_code':'PAYMENT_INSTRUCTION','source_sha256':'digest',
         'document_errors':['OCR_PAGE_FAILED'],'pages':[{'number':1,'text':'original evidence'}],
         'fields':[{'key':'amount','status':'conflict','value':None,'effective_value':None,
                    'issues':['LOW_OCR_SCORE','EVIDENCE_BBOX_MISSING'],
                    'candidates':[{'value':'1.01'},{'value':'2.02'}]},
                   {'key':'currency','status':'accepted','value':'CNY','effective_value':'CNY',
                    'method':'code_mapping','value_origin':'code'}]}]}


def decision(identity='PAY1:amount', **changes):
    return dict(id=identity,value='9007199254740993.01',value_origin='ai',
                verification_status='conflict',confidence=None,reason='best working value',
                reminder='confirm scan',evidence_refs=[{'doc_code':'PAY1','page':1,'text':'evidence'}],**changes)


class SdkResolutionTests(unittest.TestCase):
    def assert_resolution_errors(self, output, payload, returned_ids=(), failed_ids=()):
        returned_ids=set(returned_ids);failed_ids=set(failed_ids);expected=[]
        for item in payload['items']:
            identity=item['id']
            if identity in failed_ids:
                expected.append({'id':identity,'code':'SDK_FIELD_RESOLUTION_ITEM_ERROR'})
            elif identity not in returned_ids:
                expected.append({'id':identity,'code':'AI_FIELD_MISSING_OR_DUPLICATE_ID'})
        self.assertEqual(output['field_resolution']['errors'],expected)

    def test_payload_keeps_full_document_evidence_once_without_item_copies(self):
        source=receipt(); captured=[]
        source['documents'][0]['fields'][0]['candidates'][0]['evidence']=[
            {'text':'complete source text'*100+'UNIQUE_EVIDENCE_MARKER','page':1,'bbox':[.1,.2,.3,.4]}]
        expected=deepcopy(source)
        def run(_,payload):
            captured.append(payload)
            return {'items':[],'model_trace':[]}
        resolve_parse_fields(source,run)
        payload=captured[0]
        self.assertEqual(source,expected)
        # The frozen-but-absent keys are appended for the SDK; every extracted field is sent verbatim
        # and in place, and the caller's receipt is still untouched (asserted just above).
        sent=payload['documents'][0]['fields']
        original=expected['documents'][0]['fields']
        self.assertEqual(sent[:len(original)],original)
        self.assertEqual([field['key'] for field in sent],
                         ['amount','currency',*[key for key in PAYMENT_FIELD_KEYS
                                                if key not in {'amount','currency'}]])
        self.assertEqual([item['id'] for item in payload['items']],
                         [f'PAY1:{key}' for key in PAYMENT_FIELD_KEYS if key!='currency'])
        self.assertIn('PAY1:amount_in_words',[item['id'] for item in payload['items']])
        self.assertIn('PAY1:payee',[item['id'] for item in payload['items']])
        self.assertIn('documents[].fields',payload['field_evidence_instruction'])
        for item in payload['items']:
            self.assertEqual(set(item),{'id','definition','current_value','gaps'})
            field=next(f for f in payload['documents'][0]['fields'] if f['key']==item['definition']['key'])
            self.assertEqual(item['current_value'],field['value'])
            self.assertEqual(item['gaps'],field['issues'])
        # Evidence travels once, inside ``documents``; an item must never embed its own copy of the
        # field or its candidates. The unique marker therefore appears exactly once in the payload.
        self.assertEqual(json.dumps(payload).count('UNIQUE_EVIDENCE_MARKER'), 1)
        for item in payload['items']:
            self.assertNotIn('field', item)
            self.assertNotIn('candidates', item)

    def test_empty_document_fields_instantiate_and_cover_fixed_schema_as_unknown(self):
        source=receipt();source['documents'][0]['fields']=[];calls=[]
        def run(operation,payload):
            calls.append((operation,payload))
            return {'items':[],'model_trace':[]}
        output=resolve_parse_fields(source,run)
        fields=output['documents'][0]['fields']
        self.assertEqual([field['key'] for field in fields],list(PAYMENT_FIELD_KEYS))
        self.assertEqual(calls[0][0],'field_resolution')
        payload_fields=calls[0][1]['documents'][0]['fields']
        self.assertEqual([field['key'] for field in payload_fields],list(PAYMENT_FIELD_KEYS))
        self.assertEqual([item['id'] for item in calls[0][1]['items']],
                         [f'PAY1:{key}' for key in PAYMENT_FIELD_KEYS])
        for field in fields:
            self.assertIsNone(field['value'])
            self.assertEqual(field['verification_status'],'needs_review')
            self.assertEqual(field['absence_kind'],'unknown')
            self.assertIn('RULE_FIELD_NOT_INSTANTIATED',field['issues'])

    def test_low_ocr_conflict_no_box_and_document_error_do_not_block_sdk_value(self):
        original=receipt(); snapshot=deepcopy(original); calls=[]
        def run(operation,payload):
            calls.append((operation,payload))
            return {'items':[decision()], 'model_trace':[{'route':'offline_stub'}], 'error':None}
        output=resolve_parse_fields(original,run)
        field=output['documents'][0]['fields'][0]
        self.assertEqual(original,snapshot)
        self.assertEqual(calls[0][0],'field_resolution')
        payload=calls[0][1]
        self.assertEqual((payload['parse_run_id'],payload['task_id'],payload['task_version']),('parse-1',17,3))
        self.assertEqual(payload['source_scope'],{'doc_code':'PAY1','source_sha256':'digest'})
        ids=[i['id'] for i in payload['items']]
        self.assertEqual(ids,[f'PAY1:{key}' for key in PAYMENT_FIELD_KEYS if key!='currency'])
        self.assertEqual(field['value'],'9007199254740993.01')
        self.assertEqual(field['effective_value'],field['value'])
        self.assertEqual(field['verification_status'],'conflict')
        self.assertEqual(field['value_origin'],'ai')
        self.assertEqual(field['candidates'],snapshot['documents'][0]['fields'][0]['candidates'])
        self.assertIsNone(field['confidence'])
        self.assertIsNone(field['source'])
        self.assertEqual(field['location_status'],'unavailable')
        projection=output['documents'][0]['rule_fields']['amount']
        self.assertEqual(projection['value'],field['value'])
        self.assertEqual(projection['verification_status'],'conflict')
        self.assertEqual(projection['reminder'],'confirm scan')
        # The answered item carries no diagnostic; the other frozen keys report their own and do not
        # disturb it (per-item isolation, consensus §二.2).
        self.assert_resolution_errors(output,payload,returned_ids={'PAY1:amount'})
        resolve_parse_fields(output,lambda *_:self.fail('must reuse applied decision'))

    def test_invalid_ids_and_items_isolate_valid_field(self):
        source=receipt();source['documents'][0]['fields'].append({'key':'payee','status':'missing','value':None})
        good=decision('PAY1:payee'); good['value']='New payee';good['confidence']=.01
        out=resolve_parse_fields(source,lambda *_:{'items':[decision(),decision(),good,{'id':'OTHER:amount'}]})
        self.assertIsNone(out['documents'][0]['fields'][0]['value'])
        self.assertEqual(out['documents'][0]['fields'][2]['value'],'New payee')
        self.assertEqual({e['code'] for e in out['field_resolution']['errors']},
                         {'AI_FIELD_MISSING_OR_DUPLICATE_ID','AI_FIELD_UNREQUESTED_ID'})

    def test_float_money_wrong_document_and_nonfinite_confidence_are_technical_errors(self):
        for key,value in [('value',1.25),('confidence',float('nan')),
                          ('evidence_refs',[{'doc_code':'OTHER','page':1}])]:
            with self.subTest(key=key):
                item=decision();item[key]=value
                out=resolve_parse_fields(receipt(),lambda *_:{'items':[item]})
                self.assertIsNone(out['documents'][0]['fields'][0]['value'])
                self.assertEqual(out['field_resolution']['errors'][0]['code'],'INVALID_AI_FIELD_DTO')

    def test_sdk_failure_preserves_values_and_exposes_explicit_diagnostic(self):
        source=receipt()
        def unavailable(*_): raise ImportError('adapter unavailable')
        out=resolve_parse_fields(source,unavailable)
        original=source['documents'][0]['fields']
        actual=out['documents'][0]['fields']
        for field in original:
            self.assertEqual(next(f for f in actual if f['key']==field['key']),field,
                             'a failure must preserve every extracted field verbatim')
        self.assertEqual([field['key'] for field in actual],
                         ['amount','currency',*[key for key in PAYMENT_FIELD_KEYS
                                                if key not in {'amount','currency'}]])
        self.assertEqual(out['field_resolution']['errors'][0]['code'],'SDK_FIELD_RESOLUTION_UNAVAILABLE')
        self.assertEqual(out['documents'][0]['rule_fields']['currency']['value'],'CNY')

    def test_item_error_preserves_existing_ai_working_value_without_marking_applied(self):
        source=receipt();field=source['documents'][0]['fields'][0]
        calls=[]
        field.update(value='12.34',effective_value='12.34',value_origin='ai',
                     source={'page':1,'bbox':[.1,.2,.3,.4]},verification_status='needs_review')
        original=deepcopy(field)
        item=decision();item['error']='SDK_EXECUTION_FAILED'
        with patch('app.parsing.contracts.validate_field_resolution',side_effect=AssertionError('must skip validation')):
            out=resolve_parse_fields(source,lambda _,payload:(calls.append(payload) or {'items':[item]}))
        actual=out['documents'][0]['fields'][0]
        for key in ('value','effective_value','source','value_origin','candidates'):
            self.assertEqual(actual[key],original[key])
        self.assertFalse(actual.get('ai_resolution_applied'))
        self.assertEqual(actual['verification_status'],'needs_review')
        self.assertIn('SDK_FIELD_RESOLUTION_ITEM_ERROR',actual['issues'])
        self.assert_resolution_errors(out,calls[0],returned_ids={'PAY1:amount'},
                                      failed_ids={'PAY1:amount'})
        self.assertEqual(out['documents'][0]['rule_fields']['amount']['value'],'12.34')

    def test_ai_bbox_must_match_parser_owned_source_box(self):
        source=receipt(); field=source['documents'][0]['fields'][0]
        actual={'page':28,'bbox':[.14,.22,.88,.29],'text':'Working capital purposes',
                'block_id':'p28b2'}
        field['candidates']=[{'method':'ocr_semantic','evidence':[actual]}]
        item=decision();item['evidence_refs']=[
            {'doc_code':'PAY1','page':28,'bbox':[.14,.22,.88,.29],'text':'working capital'}]
        item['evidence_refs'].append(
            {'doc_code':'PAY1','page':28,'bbox':[.2,.3,.4,.5],'text':'unverified invented box'})
        out=resolve_parse_fields(source,lambda *_:{'items':[item]})
        resolved=out['documents'][0]['fields'][0]
        self.assertEqual(resolved['value'],'9007199254740993.01')
        self.assertEqual(resolved['evidence_refs'][0]['bbox'],actual['bbox'])
        self.assertIsNone(resolved['evidence_refs'][1]['bbox'])
        self.assertEqual(resolved['source'],{'page':28,'bbox':actual['bbox']})
        self.assertEqual(resolved['location_status'],'available')

    def test_ai_text_evidence_survives_when_bbox_is_not_in_original_candidates(self):
        source=receipt();field=source['documents'][0]['fields'][0]
        field['candidates']=[{'method':'ocr_semantic','evidence':[
            {'page':32,'bbox':[.1,.2,.9,.25],'text':'accept RMB bank acceptance drafts'}]}]
        item=decision();item['evidence_refs']=[{'doc_code':'PAY1','page':34,
                                                  'bbox':[.2,.2,.7,.3],'text':'discounting bank drafts'}]
        out=resolve_parse_fields(source,lambda *_:{'items':[item]})
        resolved=out['documents'][0]['fields'][0]
        self.assertEqual(resolved['value'],'9007199254740993.01')
        self.assertEqual(resolved['evidence_refs'][0]['text'],'discounting bank drafts')
        self.assertIsNone(resolved['evidence_refs'][0]['bbox'])
        self.assertIsNone(resolved['source'])
        self.assertEqual(resolved['location_status'],'unavailable')

    def test_mixed_item_error_does_not_block_normal_resolution(self):
        source=receipt();source['documents'][0]['fields'].append(
            {'key':'payee','status':'missing','value':None,'value_origin':'unknown','source':None})
        calls=[]
        failed={'id':'PAY1:payee','error':'SDK_ITEM_FAILED','value_origin':'ai','value':'must not apply'}
        out=resolve_parse_fields(source,lambda _,payload:(calls.append(payload) or {'items':[failed,decision()]}))
        fields=out['documents'][0]['fields']
        self.assertEqual(fields[0]['value'],'9007199254740993.01')
        self.assertTrue(fields[0]['ai_resolution_applied'])
        self.assertIsNone(fields[2]['value'])
        self.assertIsNone(fields[2]['source'])
        self.assertEqual(fields[2]['value_origin'],'unknown')
        self.assertEqual(fields[2]['verification_status'],'needs_review')
        self.assertFalse(fields[2].get('ai_resolution_applied'))
        self.assert_resolution_errors(out,calls[0],returned_ids={'PAY1:amount','PAY1:payee'},
                                      failed_ids={'PAY1:payee'})

    def test_cached_refresh_is_opt_in_and_human_values_are_not_overwritten(self):
        source=receipt();source['documents'][0]['fields'][1]['value_origin']='human'
        offline=refresh_parse_result(source,runner=lambda *_:self.fail('offline refresh must not call SDK'))
        self.assertNotIn('field_resolution',offline)
        resolved=refresh_parse_result(source,resolve_with_ai=True,runner=lambda *_:{'items':[decision()]})
        self.assertEqual(resolved['documents'][0]['fields'][0]['value'],'9007199254740993.01')
        self.assertEqual(resolved['documents'][0]['fields'][1]['value'],'CNY')

    def test_sdk_canonical_value_is_not_rejected_by_historical_alias(self):
        machine={'value_origin':'ai','verification_status':'needs_review','effective_value':'A'}
        projected=project_rule_fields('COMMERCIAL_CONTRACT',{'seller':'A','old_seller':'B',
            '_parsing':{'fields':{'seller':{'status':'accepted','machine':machine},
                                  'old_seller':{'machine':{'label':'销售方/卖方/服务提供方'}}}}})
        self.assertEqual(projected['seller']['value'],'A')
        self.assertEqual(projected['seller']['verification_status'],'needs_review')

    def test_current_adjudication_has_priority_over_import_receipt(self):
        current={'status':'accepted','machine':{'value_origin':'ai','verification_status':'conflict'}}
        projected=project_rule_fields('PAYMENT_INSTRUCTION',{'amount':'12.34',
            '_parsing':{'fields':{'amount':{'status':'missing','machine':{'verification_status':'missing'}}}},
            '_parsing_current':{'fields':{'amount':current}}})
        self.assertEqual(projected['amount']['status'],'accepted')
        self.assertEqual(projected['amount']['verification_status'],'conflict')

    def test_commitment_is_canonical_missing_spec_not_falsely_extracted(self):
        projected=project_rule_fields('FACILITY_LETTER',{})
        self.assertIsNone(projected['commitment']['value'])
        self.assertEqual(projected['commitment']['status'],'missing')
        self.assertIn('RULE_FIELD_EXTRACTION_SPEC_MISSING',projected['commitment']['issues'])

    def test_sdk_currency_uses_fixed_type_without_old_ocr_vocabulary_gate(self):
        source=receipt();field=source['documents'][0]['fields'][1]
        calls=[]
        field.update(method='ocr_semantic',value_origin='unknown')
        item=decision('PAY1:currency');item['value']='CHF'
        out=resolve_parse_fields(source,lambda _,payload:(calls.append(payload) or {'items':[decision(),item]}))
        self.assertEqual(out['documents'][0]['fields'][1]['value'],'CHF')
        # The answered item is clean; unanswered frozen keys report their own diagnostics and must
        # not be mistaken for a failure of the currency decision.
        self.assert_resolution_errors(out,calls[0],returned_ids={'PAY1:amount','PAY1:currency'})

    def test_normal_parse_routes_pending_fields_to_shared_adapter_before_projection(self):
        calls=[]
        def run(operation,payload):
            calls.append(payload)
            item=decision(payload['items'][0]['id'])
            item['evidence_refs'][0]['doc_code']=payload['source_scope']['doc_code']
            return {'items':[item],'model_trace':[{'route':'offline_stub'}]}
        pipeline=ParsingPipeline(ParserSettings(_env_file=None,result_cache_enabled=False),
                                 ocr=object(),semantic=object(),business_runner=run)
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'payment.pdf';source.write_bytes(b'offline synthetic')
            with patch.object(pipeline,'parse_document',return_value=receipt()['documents'][0]):
                out=pipeline.parse([{'path':str(source),'filename':'payment.pdf'}],run_id='run-normal')
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0]['parse_run_id'],'run-normal')
        self.assertEqual(out['documents'][0]['rule_fields']['amount']['value'],'9007199254740993.01')
        self.assertEqual(out['documents'][0]['status'],'needs_review')


def test_ai_decision_is_the_value_downstream_rules_read(self):
        """C seam: the value the SDK selects becomes the working value in the rule projection."""
        source=receipt()
        source['documents'][0]['fields'][0]['suggested_value']='1.01'
        item=decision('PAY1:amount')
        item.update(value='9.99',verification_status='verified',confidence=.8,reason='contract total',
                    reminder=['核对含税口径'],evidence_refs=[{'doc_code':'PAY1','page':1,'bbox':[.1,.2,.3,.4]}])
        out=resolve_parse_fields(source,lambda *_:{'items':[item],'model_trace':[{'route':'offline_stub'}]})

        field=next(f for f in out['documents'][0]['fields'] if f['key']=='amount')
        self.assertEqual((field['value'],field['value_origin'],field['ai_resolution_applied']),
                         ('9.99','ai',True))
        projection=out['documents'][0]['rule_fields']['amount']
        self.assertEqual(projection['value'],'9.99','the AI working value is what downstream reads')
        self.assertEqual(projection['value_origin'],'ai')
        self.assertEqual(projection['verification_status'],'verified')
        self.assertEqual(projection['reason'],'contract total')
        self.assertEqual(projection['reminder'],['核对含税口径'])
        self.assertEqual(projection['evidence_refs'],[{'doc_code':'PAY1','page':1,'bbox':[.1,.2,.3,.4]}])
        # The suggestion and the candidates survive the decision: value and suggestion stay separate.
        self.assertEqual(projection['suggested_value'],'1.01')
        self.assertEqual(projection['candidates'],source['documents'][0]['fields'][0]['candidates'])


if __name__=='__main__': unittest.main()
