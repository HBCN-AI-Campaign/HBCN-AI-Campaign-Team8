"""Offline HTTP-boundary checks; synthetic model responses prove wiring only."""
from copy import deepcopy
from io import BytesIO
import base64
import hashlib
import json
import unittest
from unittest.mock import Mock

import httpx
from PIL import Image

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.pipeline import ParsingPipeline, validate_candidate
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.registry import FIELDS, QUNIT


def page(number=7):
    buf=BytesIO();Image.new('RGB',(600,800),'white').save(buf,format='PNG')
    return Page(number,600,800,buf.getvalue(),[Block(f'p{number}b0','NT',[.2,.3,.4,.4],.8,'fixture')])


class RegionPayloadTests(unittest.TestCase):
    def config(self, **kwargs):
        return ParserSettings(_env_file=None,vision_base_url='https://offline.invalid/v1',
            vision_api_key='offline',vision_model='qwen3.8-flash',vision_image_enabled=True,**kwargs)

    def test_actual_crop_bytes_local_blocks_and_original_output_geometry(self):
        for image_only in (False,True):
            with self.subTest(image_only=image_only):
                p=page();outside=Block('outside','OTHER',[.7,.8,.9,.9],1,'fixture');p.blocks.append(outside)
                old=validate_candidate(dict(key=QUNIT['key'],value='MT',raw_value='NT',
                    block_ids=['p7b0'],page=7,visual_state='clear'),QUNIT,[p],'vision')
                captures=[]
                def handler(request):
                    body=json.loads(request.content);content=body['messages'][1]['content']
                    data=json.loads(content[0]['text']);captures.append((data,content))
                    value=dict(key=QUNIT['key'],value='MT',raw_value='MT',page=7,
                        block_ids=[] if image_only else ['p7r1b0'],visual_state='clear',bbox=[0,0,1,1])
                    return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'fields':[value]})}}]})
                ocr=Mock()
                if image_only:ocr.analyze.side_effect=ParseError('OCR_REQUEST_FAILED')
                else:ocr.analyze.return_value=[Block('local','MT',[.25,.25,.75,.75],1,'fixture')]
                with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                    provider=OpenAICompatibleVisionProvider(self.config(),client)
                    candidates={QUNIT['key']:[old]};before=deepcopy(old)
                    attempts=ParsingPipeline(self.config(),ocr=ocr,semantic=provider)._retry_regions([p],'WAYBILL',[QUNIT],candidates)
                attempt=attempts[0];data,content=captures[0]
                image=base64.b64decode(next(x['image_url']['url'] for x in content if x['type']=='image_url').split(',',1)[1])
                self.assertNotEqual(image,p.image)
                self.assertEqual(hashlib.sha256(image).hexdigest(),attempt['image_sha256'])
                self.assertEqual(data['pages'][0]['page'],7)
                blocks={b['id']:b for b in data['pages'][0]['blocks']}
                self.assertNotIn('outside',blocks)
                if not image_only:
                    for a,b in zip(blocks['p7r1b0']['bbox'],[.25,.25,.75,.75]):self.assertAlmostEqual(a,b)
                result=candidates[QUNIT['key']][-1]
                self.assertEqual(candidates[QUNIT['key']][0],before)
                if image_only:
                    self.assertIsNone(result['source'])
                    self.assertIsNone(result['evidence'][-1]['bbox'])
                    self.assertEqual(result['evidence'][-1]['image_sha256'],attempt['image_sha256'])
                else:
                    box=attempt['bbox'];expected=[box[0]+.25*(box[2]-box[0]),box[1]+.25*(box[3]-box[1]),
                        box[0]+.75*(box[2]-box[0]),box[1]+.75*(box[3]-box[1])]
                    for a,b in zip(result['source']['bbox'],expected):self.assertAlmostEqual(a,b)
                    self.assertEqual(result['evidence'][0]['bbox'],result['source']['bbox'])

    def test_context_fields_send_enlarged_whole_group_notes_and_adjacent_pages_without_ocr(self):
        for kind,key in [('DRAWDOWN_INSTRUCTION','interest_rate'),('PAYMENT_INSTRUCTION','amount_in_words')]:
            with self.subTest(key=key):
                spec=next(s for s in FIELDS[kind] if s['key']==key)
                p=page();before_page=page(6);after_page=page(8)
                old=validate_candidate(dict(key=key,value='uncertain text',raw_value='uncertain text',
                    block_ids=[],page=7,visual_state='ambiguous'),spec,[p],'vision')
                captured=[]
                def handler(request):
                    body=json.loads(request.content);captured.append(body)
                    return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'fields':[
                        dict(key=key,value=None,raw_value='',block_ids=[],page=7,visual_state='ambiguous',reason='Unreadable fixture')
                    ]})}}]})
                ocr=Mock();ocr.analyze.side_effect=AssertionError('Must not repeat OCR')
                with httpx.Client(transport=httpx.MockTransport(handler)) as client:
                    provider=OpenAICompatibleVisionProvider(self.config(),client)
                    candidates={key:[old]}
                    attempts=ParsingPipeline(self.config(),ocr=ocr,semantic=provider)._retry_regions(
                        [before_page,p,after_page],kind,[spec],candidates)
                ocr.analyze.assert_not_called()
                self.assertEqual(attempts[0]['bbox'],[0,0,1,1])
                self.assertEqual(attempts[0]['image_width'],1200)
                content=captured[0]['messages'][1]['content'];data=json.loads(content[0]['text'])
                self.assertEqual(data['fields'],[spec])
                self.assertEqual([x['page'] for x in data['pages']],[7,6,8])
                images=[base64.b64decode(x['image_url']['url'].split(',',1)[1]) for x in content if x['type']=='image_url']
                self.assertEqual(len(images),3)
                self.assertNotEqual(images[0],p.image)
                self.assertEqual(images[1:], [before_page.image,after_page.image])
                self.assertIsNone(candidates[key][-1]['normalized_value'])
                self.assertIn('VISUAL_AMBIGUOUS',candidates[key][-1]['issues'])
                self.assertEqual(len(candidates[key]),2)

    def test_blind_transcription_keeps_note_but_excludes_ocr_candidates_and_gold(self):
        p=page();spec=next(s for s in FIELDS['DRAWDOWN_INSTRUCTION'] if s['key']=='interest_rate')
        spec={**spec,'expected':'SECRET_GOLD','candidate_value':'SECRET_CANDIDATE'}
        requests=[]
        def handler(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{"raw_text":"","visual_state":"ambiguous"}'}}]})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            OpenAICompatibleVisionProvider(self.config(),client).transcribe_region(p,spec)
        text=requests[0]['messages'][1]['content'][0]['text'];data=json.loads(text)
        self.assertEqual(data['page'],7)
        self.assertEqual(data['field']['note'],spec['note'])
        self.assertNotIn('SECRET',text)
        self.assertNotIn('blocks',text)

    def test_context_retry_is_bounded_and_does_not_use_empty_page_candidates(self):
        spec=next(s for s in FIELDS['DRAWDOWN_INSTRUCTION'] if s['key']=='interest_rate')
        p=page();empty=validate_candidate(dict(key=spec['key'],value=None,raw_value='',
            block_ids=[],page=7,visual_state='not_checked'),spec,[p],'vision')
        ocr=Mock();semantic=Mock()
        pipeline=ParsingPipeline(self.config(),ocr=ocr,semantic=semantic)
        self.assertEqual(pipeline._retry_regions([p],'DRAWDOWN_INSTRUCTION',[spec],{spec['key']:[empty]}),[])
        nonempty={**empty,'raw_value':'unresolved marks'}
        pipeline.cfg.regional_retry_pages=0
        self.assertEqual(pipeline._retry_regions([p],'DRAWDOWN_INSTRUCTION',[spec],{spec['key']:[nonempty]}),[])
        ocr.analyze.assert_not_called();semantic.extract.assert_not_called()


if __name__=='__main__':unittest.main()
