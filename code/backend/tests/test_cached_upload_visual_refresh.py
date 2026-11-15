"""Normal upload/cache integration with synthetic pixel transport; no OCR or network."""
from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import httpx
from PIL import Image

from app.parsing.cache import ResultCache, context_version, file_digest
from app.parsing.config import ParserSettings
from app.parsing.contracts import Page
from app.parsing.pipeline import ParsingPipeline, field_resolution_definitions
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.registry import SCHEMA_VERSION
from app.parsing.rule_fields import RULE_FIELD_SCHEMA_VERSION


class CachedUploadVisualTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.socket.connect_ex',
                       'socket.create_connection', 'subprocess.Popen',
                       'app.parsing.providers.TextInSdkProvider._parse',
                       'app.parsing.providers.PaddleHttpProvider.analyze'):
            guard=patch(target, side_effect=AssertionError('OFFLINE_BOUNDARY'))
            guard.start(); self.addCleanup(guard.stop)
        temporary=TemporaryDirectory(); self.addCleanup(temporary.cleanup)
        self.root=Path(temporary.name)
        guard=patch('app.config.UPLOAD_DIR',self.root); guard.start(); self.addCleanup(guard.stop)
        self.cfg=ParserSettings(_env_file=None,result_cache_enabled=True,
            result_cache_dir=str(self.root/'cache'),vision_base_url='https://offline.invalid/v1',
            vision_api_key='offline',vision_image_enabled=True,vision_model='qwen3.8-flash')
        self.wires=[]; self.sdk=[]; self.rendered=[]; self.failure=False
        self.values={'payment_account':'246-13579-0','amount_in_words':'ONE THOUSAND ONLY',
                     'payee_bank_code':'BANKTESTXXX','interest_rate':'synthetic one-year selection'}
        def transport(request):
            wire=json.loads(request.content); self.wires.append(wire)
            if self.failure:return httpx.Response(500,json={'error':'offline synthetic failure'})
            data=json.loads(wire['messages'][1]['content'][0]['text'])
            self.assertTrue(data['image_only'])
            fields=[dict(key=spec['key'],value=self.values[spec['key']],raw_value=self.values[spec['key']],
                page=1,block_ids=[],visual_state='clear',verification_status='verified',
                reason='visible synthetic selection',reminder=[])
                for spec in data['fields'] if spec['key'] in self.values]
            response=dict(fields=fields,observations=[
                dict(label='Contract No.',text='SYNTHETIC-NA-A',page=1,visual_state='clear'),
                dict(label='Invoice No.',text='SYNTHETIC-NA-B',page=1,visual_state='clear')])
            return httpx.Response(200,json=dict(choices=[dict(finish_reason='stop',
                message=dict(content=json.dumps(response)))],usage={}))
        self.client=httpx.Client(transport=httpx.MockTransport(transport));self.addCleanup(self.client.close)
        self.provider=OpenAICompatibleVisionProvider(self.cfg,client=self.client)
        def render(path,numbers,cfg):
            self.rendered.append(list(numbers)); image=BytesIO()
            Image.new('RGB',(60,80),'white').save(image,format='PNG')
            return [Page(n,60,80,image.getvalue()) for n in numbers],[]
        seam=patch('app.parsing.selective_visual.render_selected_pages',side_effect=render)
        seam.start();self.addCleanup(seam.stop)

    def seed(self,kind,human=None):
        path=self.root/(kind+'.pdf');path.write_bytes(('synthetic '+kind).encode())
        digest=file_digest(path)
        source=dict(block_id='source-block',page=1,text='original synthetic labels and options',
                    bbox=[.1,.1,.8,.5],method='textin_sdk',score=.99)
        fields=[]
        for key,definition in field_resolution_definitions(kind).items():
            row=dict(key=key,label=key,data_type=definition['data_type'],kind='text',required=False,
                value=None,effective_value=None,status='needs_review',verification_status='missing',
                issues=[],candidates=[])
            if key in self.values or key=='commitment':
                row['candidates']=[dict(key=key,method='ocr_semantic',value=None,raw_value=None,
                    normalized_value=None,evidence=[deepcopy(source)],issues=[],scope={'pages':[1]})]
            if key==human:row.update(value='human value',effective_value='human value',value_origin='human')
            fields.append(row)
        document=dict(type_code=kind,source_filename=path.name,pdf_file='uploads/'+path.name,
            source_sha256=digest,page_count=1,fields=fields,status='needs_review',issues=[],
            ocr_text_pages=[dict(page=1,text='complete immutable OCR text')])
        version=context_version(self.cfg,SCHEMA_VERSION+':'+RULE_FIELD_SCHEMA_VERSION,kind)
        cache=ResultCache(root_dir=self.cfg.result_cache_dir)
        cache.store(digest,self.cfg.ocr_provider,self.cfg.vision_model,version,document,'old-origin')
        return dict(path=str(path),filename=path.name,type_code=kind,pdf_url=document['pdf_file']),document,cache,version

    def upload(self,item):
        def runner(operation,payload):
            self.sdk.append(deepcopy(payload));items=[]
            for requested in payload['items']:
                key=requested['definition']['key']
                field=next(f for f in payload['documents'][0]['fields'] if f['key']==key)
                vision=[c for c in field['candidates'] if c.get('method')=='vision']
                value=vision[-1]['value'] if vision else None
                items.append(dict(id=requested['id'],value=value,value_origin='ai',
                    verification_status='verified' if value else 'missing',reason='synthetic SDK selection',
                    reminder=[],evidence_refs=[]))
            return dict(items=items,model_trace=[])
        pipeline=ParsingPipeline(self.cfg,ocr=Mock(),semantic=self.provider,business_runner=runner)
        with patch.object(pipeline,'parse_document',side_effect=AssertionError('MUST_REUSE_OCR')):
            return pipeline.parse([item],run_id='new-upload')

    def test_cached_payment_enrichment_reaches_sdk_and_second_upload_reuses_pixels(self):
        item,original,cache,version=self.seed('PAYMENT_INSTRUCTION')
        first=self.upload(item);second=self.upload(item)
        self.assertEqual(len(self.wires),1);self.assertEqual(self.rendered,[[1]])
        for result in (first,second):
            doc=result['documents'][0]
            self.assertEqual(doc['cache']['from_run_id'],'old-origin')
            self.assertEqual([o['text'] for o in doc['visual_observations']],['SYNTHETIC-NA-A','SYNTHETIC-NA-B'])
            for key in ('payment_account','amount_in_words','payee_bank_code'):
                field=next(f for f in doc['fields'] if f['key']==key)
                self.assertEqual(field['value'],self.values[key])
                self.assertEqual(field['candidates'][0],next(f for f in original['fields'] if f['key']==key)['candidates'][0])
        stored=cache.load(original['source_sha256'],self.cfg.ocr_provider,self.cfg.vision_model,version)['document']
        self.assertEqual(stored['ocr_text_pages'],original['ocr_text_pages'])
        self.assertTrue(all(not f.get('ai_resolution') for f in stored['fields']))
        with patch('app.parsing.selective_visual.SYSTEM_PROMPT','changed synthetic prompt'):
            self.upload(item);self.upload(item)
        self.assertEqual(len(self.wires),2)

    def test_cached_drawdown_only_rate_uses_visual_decision_and_human_value_survives(self):
        item,_,_,_=self.seed('DRAWDOWN_INSTRUCTION',human='commitment')
        first=self.upload(item);self.upload(item)
        self.assertEqual(len(self.wires),1)
        data=json.loads(self.wires[0]['messages'][1]['content'][0]['text'])
        self.assertEqual([s['key'] for s in data['fields']],['interest_rate'])
        doc=first['documents'][0]
        rate=next(f for f in doc['fields'] if f['key']=='interest_rate')
        self.assertEqual(rate['value'],self.values['interest_rate'])
        self.assertEqual(rate['verification_status'],'verified')
        self.assertEqual(next(f for f in doc['fields'] if f['key']=='commitment')['value'],'human value')
        self.assertTrue(all(i['definition']['key']!='interest_rate' for p in self.sdk for i in p['items']))

    def test_visual_failure_preserves_original_candidates_and_sdk_continues(self):
        item,original,_,_=self.seed('PAYMENT_INSTRUCTION')
        self.failure=True
        result=self.upload(item)
        self.assertTrue(self.sdk)
        for key in ('payment_account','amount_in_words','payee_bank_code'):
            field=next(f for f in result['documents'][0]['fields'] if f['key']==key)
            self.assertEqual(field['candidates'],next(f for f in original['fields'] if f['key']==key)['candidates'])
            self.assertEqual(field['selective_visual_attempt']['status'],'failed')
        self.failure=False;self.upload(item)
        self.assertEqual(len(self.wires),2)

    def test_payment_human_target_is_not_overwritten_or_given_visual_candidates(self):
        item,original,_,_=self.seed('PAYMENT_INSTRUCTION',human='payment_account')
        result=self.upload(item)
        field=next(f for f in result['documents'][0]['fields'] if f['key']=='payment_account')
        self.assertEqual(field['value'],'human value')
        self.assertEqual(field['candidates'],next(f for f in original['fields'] if f['key']=='payment_account')['candidates'])
        self.assertFalse(field.get('selective_visual'))

    def test_cached_facility_does_not_start_selective_vision(self):
        item,_,_,_=self.seed('FACILITY_LETTER')
        self.upload(item)
        self.assertEqual(self.wires,[]);self.assertEqual(self.rendered,[])


if __name__=='__main__':unittest.main()
