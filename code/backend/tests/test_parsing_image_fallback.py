"""Offline image fallback through actual HTTP adapter, parser and field SDK seam."""
from copy import deepcopy
import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models
from app.database import Base
from app.business_review.parsing_refresh import apply_document
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.pipeline import ParsingPipeline, refresh_parse_result, validate_candidate
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.registry import A


class ImageFallbackTests(unittest.TestCase):
    def test_empty_ocr_timeout_and_wrong_ocr_reach_sdk_work_value(self):
        for mode in ('empty', 'timeout', 'wrong', 'native_no_candidate'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                blocks=[Block('p1b0','Amount: 888.00',[.1,.2,.5,.3],.99,'native')]
                page=Page(1,100,100,b'synthetic-page-image',
                          blocks if mode in {'wrong','native_no_candidate'} else [],
                          needs_ocr=mode!='native_no_candidate')
                requests=[];sdk_calls=[];progress=[]
                class OCR:
                    def analyze(self, source):
                        if mode=='timeout':raise ParseError('OCR_REQUEST_FAILED')
                        return source.blocks
                def http(request):
                    body=json.loads(request.content);requests.append(body)
                    content=body['messages'][1]['content']
                    data=json.loads(content[0]['text'])
                    if data['visual']:
                        self.assertEqual(body['model'],'qwen3.8-flash')
                        image=next(p['image_url']['url'] for p in content if p['type']=='image_url')
                        self.assertEqual(base64.b64decode(image.split(',',1)[1]),page.image)
                        self.assertEqual(data['pages'][0]['blocks'],[
                            dict(id=b.id,text=b.text,bbox=b.bbox) for b in page.blocks])
                        fields=[dict(key='amount',value='1234.56',raw_value='1,234.56',
                                     block_ids=[],page=1,visual_state='clear')]
                    else:
                        self.assertEqual(body['model'],'deepseek-v4.1-flash')
                        self.assertFalse(any(p['type']=='image_url' for p in content))
                        fields=[]
                    return httpx.Response(200,json={'choices':[{'finish_reason':'stop',
                        'message':{'content':json.dumps({'fields':fields})}}]})
                def runner(operation,payload):
                    sdk_calls.append(deepcopy(payload))
                    self.assertEqual(operation,'field_resolution')
                    field=next(f for f in payload['documents'][0]['fields'] if f['key']=='amount')
                    candidate=next(c for c in field['candidates'] if c['method']=='vision')
                    evidence=candidate['evidence'][-1]
                    self.assertEqual(evidence['page'],1)
                    self.assertEqual(evidence['text_origin'],'model_transcription')
                    self.assertEqual(evidence['image_sha256'],hashlib.sha256(page.image).hexdigest())
                    self.assertIsNone(evidence['bbox'])
                    self.assertIsNone(candidate['source'])
                    items=[]
                    for item in payload['items']:
                        amount=item['definition']['key']=='amount'
                        items.append(dict(id=item['id'],value='1234.56' if amount else None,
                            value_origin='ai',verification_status='needs_review',confidence=None,
                            reason='offline visual evidence',reminder='image transcription; no OCR locator',
                            evidence_refs=[dict(doc_code=payload['source_scope']['doc_code'],**evidence)] if amount else []))
                    return dict(items=items,model_trace=[{'route':'offline_stub'}])
                path=Path(folder)/'payment.pdf';path.write_bytes(b'synthetic-source')
                cfg=ParserSettings(_env_file=None,vision_base_url='https://model.example/v1',
                    vision_api_key='offline',vision_model='qwen3.8-flash',vision_image_enabled=True,
                    regional_retry_pages=0,visual_correction_fields=0,result_cache_enabled=False)
                with httpx.Client(transport=httpx.MockTransport(http)) as client:
                    provider=OpenAICompatibleVisionProvider(cfg,client)
                    pipeline=ParsingPipeline(cfg,ocr=OCR(),semantic=provider,business_runner=runner,
                                             progress=lambda **event:progress.append(event))
                    with patch('app.parsing.pipeline.prepare',return_value=[page]):
                        result=pipeline.parse([dict(path=path,filename='payment.pdf',type_code='PAYMENT_INSTRUCTION')])
                self.assertEqual(len(sdk_calls),1)
                self.assertEqual(len(requests),2 if mode in {'wrong','native_no_candidate'} else 1)
                self.assertIn('vision',[e['stage'] for e in progress])
                field=next(f for f in result['documents'][0]['fields'] if f['key']=='amount')
                self.assertEqual(field['value'],'1234.56')
                self.assertEqual(field['verification_status'],'needs_review')
                self.assertEqual(field['location_status'],'unavailable')
                self.assertIsNone(field['source'])
                self.assertEqual(result['documents'][0]['rule_fields']['amount']['value'],'1234.56')
                refreshed=refresh_parse_result(json.loads(json.dumps(result)))
                self.assertEqual(next(f for f in refreshed['documents'][0]['fields'] if f['key']=='amount')['value'],'1234.56')
                self.assert_persisted(refreshed['documents'][0],Path(folder)/'isolated.db')

    def assert_persisted(self, parsed, path):
        # Exercise the existing persistence adapter against a disposable database,
        # without task creation endpoints (which can trigger unrelated C1 calls).
        engine=create_engine('sqlite:///'+path.as_posix())
        try:
            Base.metadata.create_all(engine)
            with Session(engine) as db:
                task=models.ReviewTask(task_code='offline-image-fallback',borrower='synthetic',drawdown_currency='USD')
                doc=models.Document(task=task,doc_code=parsed['doc_code'],
                    type_code=models.DocumentType.PAYMENT_INSTRUCTION,pdf_file=parsed['pdf_file'],
                    fields={'_parsing':{'source_sha256':parsed['source_sha256'],'fields':{}}},field_sources={})
                db.add(task);db.flush()
                self.assertTrue(apply_document(doc,parsed,actor_id=0))
                db.commit();identity=doc.id
            with Session(engine) as db:
                saved=db.get(models.Document,identity)
                self.assertEqual(saved.fields['amount'],'1234.56')
                machine=saved.fields['_parsing_current']['fields']['amount']['machine']
                self.assertEqual(machine['verification_status'],'needs_review')
                self.assertEqual(machine['evidence_refs'][0]['method'],'vision_image')
                self.assertIsNone(machine['evidence_refs'][0]['bbox'])
                self.assertNotIn('amount',saved.field_sources)
                self.assertEqual(saved.fields['_rule_fields']['amount']['value'],'1234.56')
        finally:
            engine.dispose()

    def test_visual_http_failure_preserves_usable_ocr_field(self):
        source=Page(1,100,100,b'page',[Block('p1b0','123.45',[.1,.2,.5,.3],.99,'native')],needs_ocr=False)
        calls=[]
        def http(request):
            data=json.loads(request.content);calls.append(data)
            if data['model']=='qwen3.8-flash':return httpx.Response(503)
            fields=[dict(key='amount',value='123.45',raw_value='123.45',block_ids=['p1b0'],visual_state='not_checked')]
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'fields':fields})}}]})
        cfg=ParserSettings(_env_file=None,vision_base_url='https://model.example/v1',vision_api_key='offline',
            vision_model='qwen3.8-flash',vision_image_enabled=True,regional_retry_pages=0,visual_correction_fields=0)
        with tempfile.TemporaryDirectory() as folder,httpx.Client(transport=httpx.MockTransport(http)) as client:
            path=Path(folder)/'payment.pdf';path.write_bytes(b'synthetic')
            with patch('app.parsing.pipeline.prepare',return_value=[source]):
                parsed=ParsingPipeline(cfg,semantic=OpenAICompatibleVisionProvider(cfg,client)).parse_document(
                    path,path.name,type_code='PAYMENT_INSTRUCTION')
        amount=next(f for f in parsed['fields'] if f['key']=='amount')
        self.assertEqual(amount['value'],'123.45')
        self.assertEqual(amount['verification_status'],'needs_review')
        self.assertIn('SEMANTIC_HTTP_503',[e['code'] for e in parsed['issues']])

    def test_visual_page_and_model_locations_are_not_trusted(self):
        pages=[Page(n,100,100,b'image'+bytes([n]),[]) for n in (1,2)]
        candidate=dict(key='amount',value='123',raw_value='123',block_ids=['invented'],
                       visual_state='clear',source={'page':99,'bbox':[.1,.1,.3,.3]},
                       evidence=[{'page':99,'bbox':[.1,.1,.3,.3]}])
        for hint in (None,99,True,'1'):
            item=deepcopy(candidate)
            if hint is not None:item['page']=hint
            checked=validate_candidate(item,A,pages,'vision')
            self.assertEqual(checked['evidence'],[])
            self.assertIsNone(checked['source'])
            self.assertIn('IMAGE_EVIDENCE_PAGE_MISSING',checked['issues'])
        candidate['page']=2
        checked=validate_candidate(candidate,A,pages,'vision')
        self.assertEqual(checked['block_ids'],[])
        self.assertEqual([e['page'] for e in checked['evidence']],[2])
        self.assertIsNone(checked['evidence'][0]['bbox'])
        checked=validate_candidate(dict(candidate,page=99),A,[pages[0]],'vision')
        self.assertEqual(checked['evidence'],[])
        self.assertIn('IMAGE_EVIDENCE_PAGE_MISSING',checked['issues'])

    def test_empty_page_in_mixed_batch_retains_visual_evidence_and_ocr_is_unchanged(self):
        block=Block('p1b0','unrelated OCR',[.1,.1,.3,.3],.99,'native')
        pages=[Page(1,100,100,b'first',[block]),Page(2,100,100,b'second',[])]
        checked=validate_candidate(dict(value='123',raw_value='123',block_ids=[],page=2,
            visual_state='clear'),A,pages,'vision')
        self.assertEqual(checked['normalized_value'],'123')
        self.assertEqual(checked['evidence'][0]['page'],2)
        self.assertEqual(checked['evidence'][0]['method'],'vision_image')
        self.assertIsNone(checked['source'])
        self.assertEqual(block.text,'unrelated OCR')
        self.assertEqual(pages[1].blocks,[])

    def test_empty_image_input_makes_no_request_and_disabled_capability_is_explicit(self):
        cfg=ParserSettings(_env_file=None,vision_image_enabled=False)
        with httpx.Client(transport=httpx.MockTransport(lambda _:self.fail('no HTTP expected'))) as client:
            provider=OpenAICompatibleVisionProvider(cfg,client)
            self.assertEqual(provider.extract([],'PAYMENT_INSTRUCTION',[A],visual=True),[])
            with self.assertRaisesRegex(ParseError,'VISION_IMAGE_NOT_AUTHORIZED'):
                provider.extract([Page(1,100,100,b'image',[])],'PAYMENT_INSTRUCTION',[A],visual=True)


if __name__=='__main__':unittest.main()
