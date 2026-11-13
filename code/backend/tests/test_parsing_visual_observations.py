"""Offline same-call observations: source transport, not model-quality claims."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from app.business_review.c1 import _source_spans, _annotate_evidence_refs
from app.business_review.c1_evidence import authorized_source_context
from app.business_review.parsing_refresh import apply_document
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page
from app.parsing.jobs import verified_document
from app.parsing.original_text_context import original_text_context
from app.parsing.pipeline import ParsingPipeline, _visual_observations, resolve_parse_fields
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.registry import FIELDS


class VisualObservationTests(unittest.TestCase):
    def test_single_visual_send_keeps_fixed_fields_and_original_characters(self):
        specs=deepcopy(FIELDS['PAYMENT_INSTRUCTION'])
        fields=[dict(key=spec['key'],value=None,raw_value='') for spec in specs]
        observations=[dict(label='Reference',text=text,page=1,visual_state='clear',reason='visible')
                      for text in ('NA','CNA','CNA-123-NA')]
        calls=[]
        def transport(request):
            calls.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{
                'content':json.dumps({'fields':fields,'observations':observations})}}]})
        cfg=ParserSettings(_env_file=None,vision_base_url='https://offline.invalid/v1',
            vision_api_key='offline',vision_model='qwen3.8-flash',vision_image_enabled=True)
        page=Page(1,100,100,b'synthetic pixels',[])
        with httpx.Client(transport=httpx.MockTransport(transport)) as client:
            provider=OpenAICompatibleVisionProvider(cfg,client)
            result=provider.extract_with_observations([page],'PAYMENT_INSTRUCTION',specs)
        self.assertEqual(len(calls),1)
        self.assertEqual(len(specs),15)
        self.assertEqual(result,{'fields':fields,'observations':observations})
        sent=json.loads(calls[0]['messages'][1]['content'][0]['text'])
        self.assertEqual(sent['fields'],specs)
        bound=_visual_observations(observations+[dict(observations[0],page=2),
            dict(observations[0],page=True),dict(observations[0],block_id='fake',bbox=[0,0,1,1],
                 verification_status='verified')],[page],'a'*64)
        self.assertEqual([item['text'] for item in bound],['NA','CNA','CNA-123-NA','NA'])
        self.assertTrue(all(item['block_id'] is None and item['bbox'] is None for item in bound))
        self.assertTrue(all('verification_status' not in item for item in bound))
        self.assertEqual(bound[0]['image_sha256'],hashlib.sha256(page.image).hexdigest())

    def test_normal_visual_batch_and_field_sdk_keep_the_original_field_input(self):
        page=Page(1,100,100,b'pixels',[Block('p1b0','Original OCR CNA',[0,0,1,1],1,'native')],needs_ocr=False)
        class Provider:
            def extract(self,pages,tcode,specs,*,visual):
                self.mapping=deepcopy(specs)
                return []
            def extract_with_observations(self,pages,tcode,specs):
                self.visual=deepcopy(specs)
                return {'fields':[],'observations':[dict(label='Reference',text='CNA-NA',page=1,
                    visual_state='clear',reason='visible')]}
        provider=Provider()
        pipeline=ParsingPipeline(ParserSettings(_env_file=None,regional_retry_pages=0,
            visual_correction_fields=0),semantic=provider)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'source.pdf';path.write_bytes(b'PDF identity')
            with patch('app.parsing.pipeline.prepare',return_value=[page]), \
                 patch.object(pipeline,'_retry_regions',return_value=[]), \
                 patch.object(pipeline,'_correct_from_pixels',return_value=[]):
                document=pipeline.parse_document(path,'source.pdf','uploads/source.pdf',type_code='PAYMENT_INSTRUCTION')
        self.assertEqual(provider.mapping,provider.visual)
        self.assertEqual(document['ocr_text_pages'][0]['text'],'Original OCR CNA')
        self.assertEqual(document['visual_observations'][0]['text'],'CNA-NA')
        document['doc_code']='PI'
        plain=deepcopy(document);plain.pop('visual_observations')
        captured=[]
        def runner(operation,payload):
            captured.append(deepcopy(payload));return {'items':[],'model_trace':[]}
        resolve_parse_fields({'documents':[document]},runner)
        resolve_parse_fields({'documents':[plain]},runner)
        self.assertEqual(captured[0],captured[1])

    def test_server_receipt_refresh_authorization_and_unverified_quote(self):
        with tempfile.TemporaryDirectory() as folder:
            uploads=Path(folder);path=uploads/'source.pdf';path.write_bytes(b'actual uploaded bytes')
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            observation=_visual_observations([dict(label='Reference',text='NA',page=1,
                visual_state='selected',reason='visible circle')],[Page(1,100,100,b'pixels',[])],sha)[0]
            spec=FIELDS['PAYMENT_INSTRUCTION'][0]
            field=dict(spec,value='USD',effective_value='USD',status='accepted',verification_status='accepted',
                       issues=[],source=None,method='code_mapping')
            original=dict(doc_code='PI',type_code='PAYMENT_INSTRUCTION',pdf_file='uploads/source.pdf',
                source_sha256=sha,schema_version='offline',fields=[field],issues=[],page_count=1,
                ocr_text_pages=[dict(page=1,text='Source OCR text kept',method='stored_ocr')],
                visual_observations=[observation])
            request=SimpleNamespace(parse_run_id='server-run',doc_code='PI',type_code='PAYMENT_INSTRUCTION',
                pdf_file=original['pdf_file'],fields={field['key']:'USD','_visual_observations':[{'text':'untrusted'}]},
                field_confirmations={},field_evidence={},field_sources={})
            with patch('app.parsing.jobs.read_run',return_value={'id':'server-run','state':'completed',
                       'result':{'documents':[original]}}),patch('app.config.UPLOAD_DIR',uploads):
                fields,sources=verified_document(request,7)
            self.assertEqual(fields['_parsing']['visual_observations'],[observation])
            doc=SimpleNamespace(fields=fields,field_sources=sources,type_code='PAYMENT_INSTRUCTION',
                pdf_file=original['pdf_file'],doc_code='PI',id=1)
            before=deepcopy(doc.fields)
            refreshed=deepcopy(original);refreshed.pop('visual_observations')
            with patch('app.business_review.parsing_refresh.effective_statuses',return_value={field['key']:'confirmed'}):
                apply_document(doc,refreshed,actor_id=7)
            self.assertEqual(doc.fields[field['key']],before[field['key']])
            self.assertEqual(doc.fields['_parsing_current']['visual_observations'],[observation])
            with patch('app.business_review.adapter.document_path',return_value=path), \
                 patch('app.business_review.adapter.document_page_count',return_value=1):
                context=authorized_source_context(doc)
            self.assertEqual(context['coverage'],'complete')
            self.assertEqual(context['pages'],original_text_context(sha,original['ocr_text_pages'],1)['pages'])
            self.assertEqual(context['visual_observations'],[observation])
            self.assertFalse(any(span[0]=='na' for span in _source_spans({'source_context':context})))
            quote=_annotate_evidence_refs([{'doc_code':'PI','page':1,'text':'NA'}],
                [{'doc_code':'PI','source_context':context}])[0]
            self.assertEqual(quote['verification_status'],'unverified')
            self.assertEqual(quote['text'],'NA')
            self.assertNotIn('page',quote)
            with patch('app.business_review.adapter.document_path',return_value=path), \
                 patch('app.parsing.cache.file_digest',return_value='b'*64):
                mismatch=authorized_source_context(doc)
            self.assertNotIn('visual_observations',mismatch)
            self.assertEqual(mismatch['source_issue'],'ORIGINAL_SOURCE_MISMATCH')


if __name__=='__main__':
    unittest.main()
