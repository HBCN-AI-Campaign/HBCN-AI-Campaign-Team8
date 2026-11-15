"""Offline technical transport checks; synthetic values, no OCR, models or business writes."""
from copy import deepcopy
import hashlib
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from app.parsing.config import ParserSettings
from app.parsing.contracts import Page
from app.parsing.pipeline import field_resolution_definitions, _field_source_input
from app.parsing.providers import OpenAICompatibleVisionProvider
from tests.test_parsing_definition_reuse import answer, refresh_functions

from app.parsing import selective_visual as candidate


class PaymentRefreshTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect','socket.socket.connect_ex','socket.create_connection',
                       'subprocess.Popen','pypdfium2.PdfDocument',
                       'app.parsing.providers.TextInSdkProvider._parse',
                       'app.parsing.providers.PaddleHttpProvider.analyze'):
            guard=patch(target,side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start();self.addCleanup(guard.stop)
        folder=TemporaryDirectory();self.addCleanup(folder.cleanup)
        self.root=Path(folder.name);self.path=self.root/'source.pdf'
        self.path.write_bytes(b'synthetic-source-binding')
        self.sha=hashlib.sha256(self.path.read_bytes()).hexdigest()
        root=patch('app.config.UPLOAD_DIR',self.root);root.start();self.addCleanup(root.stop)
        self.cfg=ParserSettings(_env_file=None,vision_base_url='https://offline.invalid/v1',
            vision_api_key='offline',vision_model='qwen3.8-flash',vision_image_enabled=True)
        self.definitions=field_resolution_definitions('PAYMENT_INSTRUCTION')
        self.values={'payment_account':'246-13579-0','amount_in_words':'ONE THOUSAND ONLY',
                     'payee_bank_code':'BANKTESTXXX'}
        self.calls=[];self.sdk=[];self.render_calls=[];self.provider_fails=False;self.omitted=set()
        fields=[];audits={}
        ocr=dict(block_id='real-block',page=1,text='synthetic original labelled source',
                 bbox=[.1,.1,.8,.5],method='textin_sdk',score=.99)
        for key,definition in self.definitions.items():
            row=dict(key=key,label=key,data_type=definition['data_type'],kind='text',required=False,
                value=None,effective_value=None,status='needs_review',verification_status='missing',
                value_origin='ai',issues=[],candidates=[],method='code_mapping')
            if key in self.values:
                row.update(method='sdk_field_resolution',ai_resolution=answer('PI:'+key,None),
                    ai_resolution_applied=True,candidates=[
                    dict(key=key,method='ocr_semantic',value=None,raw_value=None,normalized_value=None,
                         evidence=[deepcopy(ocr)],issues=[]),
                    dict(key=key,method='vision',value=None,raw_value=None,normalized_value=None,
                         page=1,evidence=[],issues=[])])
            fields.append(deepcopy(row))
            audits[key]=dict(machine=deepcopy(row),final_value=None,status='needs_review')
        original=dict(run_id='synthetic-original',source_doc_code='PI',source_sha256=self.sha,
                      fields=audits,visual_observations=[],
                      ocr_text_pages=[dict(page=1,text=ocr['text'],method='stored_ocr')])
        self.bound=SimpleNamespace(id=1,doc_code='PI',type_code='PAYMENT_INSTRUCTION',
            pdf_file='uploads/source.pdf',field_sources={},field_verifications=[],
            fields={**{key:None for key in self.definitions},'_parsing':deepcopy(original),
                    '_parsing_current':deepcopy(original)})
        self.task=SimpleNamespace(id=88,documents=[self.bound])
        self.doc=dict(doc_code='PI',type_code='PAYMENT_INSTRUCTION',source_sha256=self.sha,
                      pdf_file=self.bound.pdf_file,page_count=1,fields=fields)
        self.receipt=dict(documents=[self.doc])
        self.original=deepcopy(self.bound.fields['_parsing'])
        def render(path,numbers,cfg):
            self.render_calls.append(numbers)
            image=BytesIO();Image.new('RGB',(60,80),'white').save(image,format='PNG')
            return [Page(1,60,80,image.getvalue())],[]
        self.render=render
        def transport(request):
            self.calls.append(json.loads(request.content))
            if self.provider_fails:return httpx.Response(500,json={'error':'synthetic failure'})
            data=json.loads(self.calls[-1]['messages'][1]['content'][0]['text'])
            self.assertTrue(data['image_only'])
            self.assertEqual(len(data['fields']),15)
            self.assertTrue(all(not page.get('blocks') for page in data['pages']))
            result=dict(fields=[dict(key=key,value=value,raw_value=value,page=1,
                block_ids=[],visual_state='clear') for key,value in self.values.items() if key not in self.omitted],
                observations=[dict(label='reference-a',text='X-ALPHA',page=1,visual_state='clear'),
                              dict(label='reference-b',text='Y-BETA',page=1,visual_state='selected')])
            return httpx.Response(200,json=dict(choices=[dict(finish_reason='stop',
                message=dict(content=json.dumps(result)))],usage={}))
        self.client=httpx.Client(transport=httpx.MockTransport(transport));self.addCleanup(self.client.close)
        self.provider=OpenAICompatibleVisionProvider(self.cfg,client=self.client)
        self.functions=refresh_functions();self.functions['_native_source_pages']=lambda *args:([],[])
        real_refresh=candidate.refresh_visual_sources
        def seam(*args,**kwargs):
            return real_refresh(*args,**kwargs,cfg=self.cfg,
                semantic=self.provider,render=self.render)
        hook=patch('app.parsing.selective_visual.refresh_visual_sources',side_effect=seam)
        hook.start();self.addCleanup(hook.stop)

    def execute(self):
        def runner(operation,payload):
            self.sdk.append(deepcopy(payload))
            return dict(items=[answer(item['id'],self.values.get(item['definition']['key']))
                for item in payload['items']],model_trace=[])
        return self.functions['_resolve_cached_result'](self.task,self.receipt,'same-version',runner)

    def apply(self,result):
        return self.functions['apply_document'](self.bound,result['documents'][0],actor_id=1,
            resolution=result['field_resolution'],resolve_with_ai=True)

    def test_new_candidates_observations_reach_normal_sdk_apply_association(self):
        result=self.execute();self.assertEqual(len(self.calls),1)
        sent={field['key']:field for field in self.sdk[0]['documents'][0]['fields']}
        for key,value in self.values.items():
            vision=[c for c in sent[key]['candidates'] if c['method']=='vision']
            self.assertEqual([c['value'] for c in vision],[value])
            self.assertIsNone(sent[key]['value'])
        self.apply(result)
        current=self.bound.fields['_parsing_current']
        observations=current['visual_observations']
        self.assertEqual([o['text'] for o in observations],['X-ALPHA','Y-BETA'])
        self.assertTrue(all(o['source_sha256']==self.sha and len(o['image_sha256'])==64 for o in observations))
        self.assertEqual(self.bound.fields['_parsing'],self.original)
        for key in set(self.definitions)-set(self.values):
            self.assertIsNone(self.bound.fields[key])
            self.assertEqual(current['fields'][key]['machine']['candidates'],
                self.original['fields'][key]['machine']['candidates'])
        for key in self.values:
            self.assertNotEqual(self.bound.fields[key],None)
            self.assertTrue(any(c['method']=='vision' and c['value'] is None
                for c in current['fields'][key]['machine']['candidates']))
        from app.business_review.c1_evidence import authorized_source_context
        from app.business_review.transaction_groups import document_summary
        with patch('app.business_review.adapter.document_page_count',return_value=1):
            context=authorized_source_context(self.bound)
            summary=document_summary(self.bound)
        self.assertEqual(context['visual_observations'],observations)
        self.assertEqual(summary['source_context']['visual_observations'],observations)

    def test_missing_one_target_keeps_other_readings_and_observations(self):
        self.omitted={'payee_bank_code'}
        result=self.execute();self.apply(result)
        current=self.bound.fields['_parsing_current']
        self.assertEqual(len(current['visual_observations']),2)
        for key in {'payment_account','amount_in_words'}:
            self.assertEqual(current['fields'][key]['machine']['selective_visual']['status'],'completed')
        self.assertFalse(current['fields']['payee_bank_code']['machine'].get('selective_visual'))
        self.assertEqual(current['fields']['payee_bank_code']['machine']['selective_visual_attempt']['issues'][0]['code'],
                         'SELECTIVE_VISUAL_EMPTY')

    def test_same_basis_calls_neither_renderer_nor_provider_again(self):
        first=self.execute();self.apply(first)
        second=self.execute();self.apply(second)
        self.assertEqual(len(self.calls),1);self.assertEqual(len(self.render_calls),1)
        self.assertEqual(second['field_resolution']['attempted_ids'],[])
        self.assertEqual(len(self.bound.fields['_parsing_current']['visual_observations']),2)

    def test_source_mismatch_never_calls_provider(self):
        self.path.write_bytes(b'different original')
        result=self.execute()
        self.assertEqual(self.calls,[]);self.assertEqual(self.render_calls,[])
        self.assertTrue(any(e['code']=='SOURCE_BINDING_MISMATCH'
            for e in result['field_resolution']['errors']))

    def test_human_value_and_candidates_remain_untouched(self):
        self.bound.fields['payment_account']='human chosen account'
        self.bound.fields['_field_edits']=[dict(field_key='payment_account')]
        result=self.execute();self.apply(result)
        self.assertEqual(self.bound.fields['payment_account'],'human chosen account')
        sent={item['definition']['key'] for item in self.sdk[0]['items']}
        self.assertNotIn('payment_account',sent)
        applied=self.bound.fields['_parsing_current']['fields']['payment_account']['machine']
        self.assertFalse(applied.get('selective_visual'))

    def test_all_human_targets_skip_visual(self):
        self.bound.fields['_field_edits']=[dict(field_key=k) for k in self.values]
        result=self.execute()
        self.assertEqual(self.calls,[]);self.assertEqual(self.render_calls,[])

    def test_failed_new_read_preserves_old_visual_candidates_and_observations(self):
        first=self.execute();self.apply(first)
        before=deepcopy(self.bound.fields['_parsing_current'])
        # A genuine new model configuration changes the visual input basis.
        self.cfg=self.cfg.model_copy(update={'vision_model':'synthetic-other-model'})
        self.provider_fails=True
        result=self.execute();self.apply(result)
        current=self.bound.fields['_parsing_current']
        self.assertEqual(current['visual_observations'],before['visual_observations'])
        for key in self.values:
            self.assertEqual(current['fields'][key]['machine']['candidates'],
                before['fields'][key]['machine']['candidates'])


if __name__=='__main__':unittest.main()
