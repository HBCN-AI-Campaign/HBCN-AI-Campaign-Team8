"""Offline records transport and server-owned image provenance boundaries."""
import base64
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

import httpx

from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.records import validate_record, normalize_records


class RecordImageEvidenceTests(unittest.TestCase):
    def setUp(self):
        guard=patch('socket.socket.connect',side_effect=AssertionError('OFFLINE_NETWORK_BLOCKED'))
        guard.start();self.addCleanup(guard.stop)

    def test_empty_ocr_reaches_http_images_but_empty_pages_do_not(self):
        requests=[]
        def respond(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop',
                'message':{'content':json.dumps({'records':[],'complete':True})}}]})
        cfg=ParserSettings(_env_file=None,vision_image_enabled=True,vision_model='qwen3.8-flash',
            vision_base_url='https://model.example/v1',vision_api_key='offline')
        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            provider=OpenAICompatibleVisionProvider(cfg,client)
            self.assertFalse(provider.extract_records([],{'key':'borrowers'},focus_page=1)['complete'])
            self.assertEqual(requests,[])
            for key in ('borrowers','facility_terms','line_items'):
                provider.extract_records([Page(7,100,100,b'actual-image',[])],{'key':key},focus_page=7)
        self.assertEqual(len(requests),3)
        for request in requests:
            self.assertEqual(request['model'],'qwen3.8-flash')
            content=request['messages'][1]['content']
            data=json.loads(content[0]['text'])
            self.assertTrue(data['image_only'])
            self.assertEqual(data['pages'][0]['blocks'],[])
            url=next(item['image_url']['url'] for item in content if item['type']=='image_url')
            self.assertEqual(base64.b64decode(url.split(',',1)[1]),b'actual-image')

    def test_image_permission_and_http_failures_remain_explicit(self):
        cfg=ParserSettings(_env_file=None,vision_image_enabled=False)
        page=Page(1,100,100,b'image',[])
        with self.assertRaisesRegex(ParseError,'VISION_IMAGE_NOT_AUTHORIZED'):
            OpenAICompatibleVisionProvider(cfg).extract_records([page],{'key':'borrowers'},focus_page=1)
        cfg=ParserSettings(_env_file=None,vision_image_enabled=True,vision_model='qwen3.8-flash',
            vision_base_url='https://model.example/v1',vision_api_key='offline')
        with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(503))) as client:
            with self.assertRaisesRegex(ParseError,'SEMANTIC_HTTP_503'):
                OpenAICompatibleVisionProvider(cfg,client).extract_records([page],{'key':'borrowers'},focus_page=1)

    def test_wrong_ocr_transcription_has_real_image_hash_and_no_model_box(self):
        page=Page(4,100,100,b'actual-page',[Block('wrong','Wrong Ltd',[.1,.1,.8,.2],.99,'native')])
        row={'name':'Actual Ltd','cell_sources':{'name':{'raw_value':'Actual Ltd','block_ids':['wrong'],
            'page':4,'bbox':[0,0,1,1],'image_sha256':'invented'}}}
        result=validate_record(row,'borrowers',[page])
        self.assertEqual(result['value']['name'],'Actual Ltd')
        source=result['cells']['name']['sources'][0]
        self.assertEqual(source['image_sha256'],hashlib.sha256(page.image).hexdigest())
        self.assertEqual(source['method'],'vision_image')
        self.assertEqual(source['text_origin'],'model_transcription')
        self.assertIsNone(source['block_id']);self.assertIsNone(source['bbox'])
        self.assertNotIn('bbox',result['value']['cell_sources']['name'])
        self.assertEqual(result['value']['block_ids'],[])
        self.assertEqual(result['status'],'needs_review')

    def test_multi_page_image_quotes_require_actual_page_and_track_continuation(self):
        pages=[Page(i,100,100,f'page{i}'.encode(),[]) for i in (1,2)]
        base={'name':'Actual Ltd','cell_sources':{'name':{'raw_value':'Actual Ltd','block_ids':[]}}}
        for page in (None,True,9):
            row=deepcopy(base)
            if page is not None:row['cell_sources']['name']['page']=page
            result=validate_record(row,'borrowers',pages)
            self.assertEqual(result['cells']['name']['sources'],[])
            self.assertIn('CELL_IMAGE_PAGE_INVALID',result['issues'])
        row=deepcopy(base);row['cell_sources']['name'].update(page=1,image_pages=[1,2])
        result=validate_record(row,'borrowers',pages)
        self.assertEqual([s['page'] for s in result['cells']['name']['sources']],[1,2])
        row['cell_sources']['name']['image_pages']=[1,9]
        self.assertEqual(validate_record(row,'borrowers',pages)['cells']['name']['sources'],[])

    def test_optional_goods_number_and_image_quote_value_mismatch(self):
        values=dict(description='Part A',quantity='2',unit='PCS',unit_price='1.25',amount='2.50',currency='USD')
        normalized=normalize_records([values],'goods_items')[0]
        self.assertNotIn('line_no',normalized)
        row=dict(values,cell_sources={k:dict(raw_value=v,page=1,block_ids=[]) for k,v in values.items()})
        row['cell_sources']['amount']['raw_value']='3.50'
        result=validate_record(row,'goods_items',[Page(1,100,100,b'image',[])])
        self.assertIn('CELL_VALUE_SOURCE_MISMATCH',result['cells']['amount']['issues'])


if __name__=='__main__':unittest.main()
