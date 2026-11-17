"""Unknown filenames route by original content; no OCR, paid AI or business DB."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi import HTTPException

from app.parsing.classification import routing_metadata
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page, ParseError
from app.parsing.pipeline import ParsingPipeline
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.execution.submission import require_document_types
from app.execution.service import _diagnostic


def original_page(text='MASTER SALES AGREEMENT', *, scanned=False):
    return Page(1,100,100,b'original-image',[] if scanned else [
        Block('p1b0',text,[0,0,1,1],1,'native_text')],needs_ocr=scanned)


class ContentClassifierTests(unittest.TestCase):
    def provider(self,result,**settings):
        requests=[]
        def reply(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop',
                'message':{'content':json.dumps(result)}}],'usage':{'total_tokens':23}})
        client=httpx.Client(transport=httpx.MockTransport(reply))
        self.addCleanup(client.close)
        cfg=ParserSettings(_env_file=None,vision_base_url='https://example.test/v1',
            vision_api_key='synthetic',semantic_model='text-model',vision_model='image-model',**settings)
        return OpenAICompatibleVisionProvider(cfg,client),requests

    def test_native_foreign_contract_uses_text_and_real_source_page(self):
        provider,requests=self.provider({'type_code':'COMMERCIAL_CONTRACT','reason':'Kaufvertrag',
            'evidence':[{'page':1,'text':'MASTER-KAUFVERTRAG'}]})
        result=provider.classify_document([original_page('MASTER-KAUFVERTRAG')])
        self.assertEqual(result['type_code'],'COMMERCIAL_CONTRACT')
        self.assertEqual(result['text_pages'],[1]);self.assertEqual(result['image_pages'],[])
        self.assertEqual(requests[0]['model'],'text-model')
        self.assertNotIn('image_url',str(requests[0]))

    def test_scan_uses_existing_authorized_image_model_without_ocr(self):
        provider,requests=self.provider({'type_code':'DRAWDOWN_INSTRUCTION','reason':'提款申请',
            'evidence':[{'page':1,'text':'Utilization Request'}]},vision_image_enabled=True)
        result=provider.classify_document([original_page(scanned=True)])
        self.assertEqual(result['image_pages'],[1]);self.assertEqual(result['text_pages'],[])
        self.assertEqual(requests[0]['model'],'image-model')
        self.assertIn('image_url',str(requests[0]))

    def test_unsupported_or_mixed_content_remains_unresolved(self):
        provider,_=self.provider({'type_code':None,'reason':'不是已登记单据或含多种独立单据','evidence':[]})
        self.assertIsNone(provider.classify_document([original_page('travel photo')])['type_code'])

    def test_fabricated_category_or_page_is_not_adopted(self):
        for code,page in [('NEW_TYPE',1),('COMMERCIAL_CONTRACT',99)]:
            provider,_=self.provider({'type_code':code,'reason':'test',
                'evidence':[{'page':page,'text':'contract'}]})
            with self.subTest(code=code,page=page),self.assertRaises(ParseError):
                provider.classify_document([original_page()])


class ContentRoutingTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'upload.pdf';self.path.write_bytes(b'synthetic original')
        self.cfg=ParserSettings(_env_file=None,result_cache_dir=str(Path(self.tmp.name)/'cache'),
            max_structure_calls=0,max_terms_calls=0,regional_retry_pages=0)

    def test_unknown_name_enters_existing_full_extraction_with_content_type(self):
        semantic=Mock()
        semantic.classify_document.return_value={'type_code':'DRAWDOWN_INSTRUCTION',
            'reason':'利用申请书标题','evidence':[{'page':1,'text':'Utilization Request'}]}
        semantic.extract.return_value=[]
        semantic.extract_with_observations.return_value={'fields':[]}
        with patch('app.parsing.pipeline.prepare',return_value=[original_page('Utilization Request')]):
            doc=ParsingPipeline(self.cfg,ocr=object(),semantic=semantic).parse_document(self.path,'random-name.pdf')
        self.assertEqual(doc['type_code'],'DRAWDOWN_INSTRUCTION')
        self.assertGreater(len(doc['fields']),0)
        self.assertTrue(semantic.extract.called);self.assertTrue(semantic.extract_with_observations.called)
        self.assertEqual(doc['classification']['content_observation']['source_sha256'],
            hashlib.sha256(self.path.read_bytes()).hexdigest())
        metadata=routing_metadata({'filename':'random-name.pdf'},doc)
        self.assertEqual(metadata['routing']['origin'],'content_model')

    def test_explicit_selection_and_existing_filename_routes_do_not_add_calls(self):
        for name,kind in [('random.pdf','DRAWDOWN_INSTRUCTION'),('支付指令.pdf',None)]:
            semantic=Mock();semantic.extract.return_value=[]
            semantic.extract_with_observations.return_value={'fields':[]}
            with patch('app.parsing.pipeline.prepare',return_value=[original_page()]):
                doc=ParsingPipeline(self.cfg,ocr=object(),semantic=semantic).parse_document(self.path,name,type_code=kind)
            semantic.classify_document.assert_not_called()
            self.assertNotEqual(doc['type_code'],'UNKNOWN')

    def test_classifier_failure_retains_original_and_never_invents_fields(self):
        semantic=Mock();semantic.classify_document.side_effect=ParseError('SEMANTIC_TIMEOUT')
        with patch('app.parsing.pipeline.prepare',return_value=[original_page()]):
            doc=ParsingPipeline(self.cfg,ocr=object(),semantic=semantic).parse_document(self.path,'random.pdf')
        self.assertEqual(doc['type_code'],'UNKNOWN');self.assertEqual(doc['fields'],[])
        self.assertEqual(doc['classification']['content_observation']['code'],'SEMANTIC_TIMEOUT')
        semantic.extract.assert_not_called()

    def test_scan_ocr_runs_once_before_classification_and_reuses_same_pages(self):
        calls=[];page=original_page(scanned=True)
        ocr=Mock()
        def read(current):
            calls.append('ocr')
            return [Block('p1b0','Utilization Request',[0,0,1,1],1,'stored_ocr')]
        ocr=SimpleNamespace(analyze=read)
        semantic=Mock()
        def classify(pages):
            calls.append('classification')
            self.assertIs(pages[0],page)
            self.assertEqual(pages[0].blocks[0].text,'Utilization Request')
            return {'type_code':'DRAWDOWN_INSTRUCTION','reason':'title','evidence':[{'page':1,'text':'Utilization Request'}]}
        semantic.classify_document.side_effect=classify
        semantic.extract.return_value=[];semantic.extract_with_observations.return_value={'fields':[]}
        with patch('app.parsing.pipeline.prepare',return_value=[page]):
            doc=ParsingPipeline(self.cfg,ocr=ocr,semantic=semantic).parse_document(self.path,'random.pdf')
        self.assertEqual(calls,['ocr','classification'])
        self.assertEqual(doc['ocr_text_pages'][0]['text'],'Utilization Request')

    def test_legacy_unknown_cache_cannot_prevent_reclassification(self):
        pipeline=ParsingPipeline(self.cfg,ocr=object(),semantic=object())
        fixed={'type_code':'DRAWDOWN_INSTRUCTION','issues':[]}
        with patch('app.parsing.pipeline.ResultCache.load',return_value={'document':{'type_code':'UNKNOWN'}}), \
                patch.object(pipeline,'parse_document',return_value=fixed) as parse, \
                patch('app.parsing.pipeline.ResultCache.store'):
            self.assertEqual(pipeline._parse_upload({'path':str(self.path),'filename':'random.pdf'},'test'),fixed)
            parse.assert_called_once()

    def test_successful_cache_retains_compatibility_and_avoids_classification(self):
        pipeline=ParsingPipeline(self.cfg,ocr=object(),semantic=object())
        doc={'type_code':'DRAWDOWN_INSTRUCTION','fields':[],'issues':[]}
        with patch('app.parsing.pipeline.ResultCache.load',return_value={'document':doc}), \
                patch('app.parsing.pipeline.ResultCache.reused',return_value=doc), \
                patch('app.parsing.pipeline.refresh_cached_decisions'), \
                patch('app.parsing.pipeline._project_document_fields'), \
                patch.object(pipeline,'parse_document') as parse:
            pipeline._parse_upload({'path':str(self.path),'filename':'random.pdf'},'test')
            parse.assert_not_called()


class SubmissionTypeDiagnosticTests(unittest.TestCase):
    def test_unresolved_types_are_named_without_leaking_paths_or_fields(self):
        docs=[{'type_code':'PAYMENT_INSTRUCTION','source_filename':'payment.pdf'},
              {'type_code':'UNKNOWN','source_filename':'C:\\private\\unknown.pdf','fields':['private account']}]
        with self.assertRaises(HTTPException) as caught:require_document_types(docs)
        diagnostic=_diagnostic(caught.exception,{'stage':'submit','id':'synthetic'},SimpleNamespace(id=1,attempts=1))
        self.assertEqual(diagnostic['code'],'DOCUMENT_TYPE_UNRESOLVED')
        self.assertIn('unknown.pdf',diagnostic['message']);self.assertIn('选择文件类别',diagnostic['message'])
        self.assertNotIn('private',str(diagnostic));self.assertNotIn('payment.pdf',str(diagnostic))

    def test_multiple_supported_documents_are_not_rejected(self):
        require_document_types([{'type_code':'COMMERCIAL_CONTRACT'},{'type_code':'COMMERCIAL_CONTRACT'},
            {'type_code':'DRAWDOWN_INSTRUCTION'},{'type_code':'PAYMENT_INSTRUCTION'}])


if __name__=='__main__':unittest.main()
