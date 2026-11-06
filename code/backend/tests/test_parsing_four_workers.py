"""Bounded two-phase parsing checks; all providers and SDK calls are isolated."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from threading import Barrier, Lock, get_ident
import tempfile
import time
import unittest
from unittest.mock import patch

from app.parsing.config import ParserSettings
from app.parsing.pipeline import ParsingPipeline, resolve_parse_fields, _resolve_parse_fields_serial
from tests.test_parsing_sdk_resolution import receipt


class ParsingFourWorkersTests(unittest.TestCase):
    def test_fields_match_serial_payloads_and_results_with_peak_four_and_stable_order(self):
        source=receipt()
        source['field_resolution']={'model_trace':[{'old':'retained once'}]}
        source['custom_metadata']={'keep':True}
        first=source['documents'][0]
        source['documents']=[{**deepcopy(first),'doc_code':f'PAY{i}','source_filename':f'{i}.pdf'} for i in range(7)]
        before=deepcopy(source)
        lock=Lock();active=0;peak=0;payloads={}
        barrier=Barrier(4)
        def runner(operation,payload):
            nonlocal active,peak
            code=payload['source_scope']['doc_code']
            with lock:
                active+=1;peak=max(peak,active)
                payloads[code]=deepcopy(payload)
            if int(code[3:])<4:barrier.wait(timeout=10)
            time.sleep(.005)
            with lock:active-=1
            return {'items':[],'model_trace':[{'code':code}]}
        events=[]
        output=resolve_parse_fields(source,runner,progress=lambda **event:events.append(event))
        expected_payloads={}
        def serial_runner(operation,payload):
            code=payload['source_scope']['doc_code']
            expected_payloads[code]=deepcopy(payload)
            return {'items':[],'model_trace':[{'code':code}]}
        expected=_resolve_parse_fields_serial(source,serial_runner)
        timing=output['field_resolution'].pop('execution')
        self.assertEqual(output,expected)
        self.assertEqual(payloads,expected_payloads)
        self.assertEqual(source,before)
        self.assertEqual(peak,4)
        self.assertEqual(timing['peak'],4)
        self.assertEqual(len(timing['groups']),7)
        self.assertTrue(all(group['calls'][0]['items']>0 for group in timing['groups']))
        self.assertEqual(events[-1]['completed_groups'],7)
        self.assertEqual(events[-1]['active_documents'],[])
        self.assertLessEqual(max(len(event['active_documents']) for event in events),4)

    def test_file_phase_uses_independent_providers_then_fields_without_nested_concurrency(self):
        lock=Lock();active=0;peak=0;ended=0;providers=[];callback_threads=[]
        barrier=Barrier(4)
        parent_thread=get_ident()
        def provider(cfg):
            value=SimpleNamespace(closed=False)
            value.close=lambda:setattr(value,'closed',True)
            providers.append(value)
            return value
        def parse_document(pipeline,path,filename,pdf_url=None,type_code=None):
            nonlocal active,peak,ended
            with lock:active+=1;peak=max(peak,active)
            index=int(filename.split('.')[0])
            if index<4:barrier.wait(timeout=10)
            pipeline.progress(stage='vision',page=1,total_pages=1)
            time.sleep(.005)
            with lock:active-=1;ended+=1
            if index==2:raise RuntimeError('isolated local file failure')
            return {**deepcopy(receipt()['documents'][0]),'source_filename':filename,'type_code':'PAYMENT_INSTRUCTION'}
        def runner(operation,payload):
            self.assertEqual(ended,7)
            return {'items':[],'model_trace':[]}
        with tempfile.TemporaryDirectory() as folder:
            uploads=[]
            for index in range(7):
                path=Path(folder)/f'{index}.pdf';path.write_bytes(str(index).encode())
                uploads.append(dict(path=str(path),filename=path.name,type_code='PAYMENT_INSTRUCTION'))
            cfg=ParserSettings(_env_file=None,result_cache_enabled=False)
            with patch('app.parsing.pipeline.RoutedOcrProvider',side_effect=provider), \
                 patch('app.parsing.pipeline.OpenAICompatibleVisionProvider',side_effect=provider), \
                 patch.object(ParsingPipeline,'parse_document',parse_document):
                pipeline=ParsingPipeline(cfg,business_runner=runner,
                    progress=lambda **event:callback_threads.append(get_ident()))
                try:output=pipeline.parse(uploads,run_id='isolated')
                finally:pipeline.close()
        self.assertEqual(peak,4)
        self.assertEqual(output['parsing_execution']['peak'],4)
        self.assertEqual([doc['source_filename'] for doc in output['documents']],[f'{i}.pdf' for i in range(7)])
        self.assertEqual([doc['doc_code'] for doc in output['documents']],
                         [f'PAYMENT_INSTRUCTION-{i:02d}' for i in range(1,8)])
        self.assertIn('parse_error',output['documents'][2])
        self.assertEqual(len(providers),16)
        self.assertTrue(all(value.closed for value in providers))
        self.assertEqual(set(callback_threads),{parent_thread})
        self.assertTrue(all(not item['cache_reused'] for item in output['parsing_execution']['groups']))

    def test_worker_setup_close_and_field_preparation_failures_are_document_local(self):
        original_serial=_resolve_parse_fields_serial
        first=deepcopy(receipt()['documents'][0])
        source={'documents':[{**deepcopy(first),'doc_code':f'PAY{i}'} for i in range(3)]}
        def resolve_one(payload,runner):
            if payload['documents'][0]['doc_code']=='PAY1':raise ValueError('isolated preparation')
            return original_serial(payload,runner)
        with patch('app.parsing.pipeline._resolve_parse_fields_serial',side_effect=resolve_one):
            result=resolve_parse_fields(source,lambda *_:{'items':[],'model_trace':[]})
        self.assertEqual(result['documents'][1],source['documents'][1])
        self.assertIn('FIELD_RESOLUTION_UNAVAILABLE',[error['code'] for error in result['field_resolution']['errors']])
        self.assertEqual(len(result['documents']),3)

        with tempfile.TemporaryDirectory() as folder:
            uploads=[]
            for index in range(2):
                path=Path(folder)/f'{index}.pdf';path.write_bytes(bytes([index]))
                uploads.append({'filename':path.name,'path':str(path),'type_code':'PAYMENT_INSTRUCTION'})
            cfg=ParserSettings(_env_file=None,result_cache_enabled=False)
            pipeline=ParsingPipeline(cfg,ocr=object(),semantic=object(),business_runner=lambda *_:{'items':[]})
            pipeline._parallel_documents=True
            def child_factory(*args,**kwargs):
                if child_factory.calls==0:
                    child_factory.calls+=1
                    raise RuntimeError('isolated construction')
                return SimpleNamespace(_parse_upload=lambda item,run_id:{**deepcopy(first),'source_filename':item['filename']},
                    close=lambda:(_ for _ in ()).throw(RuntimeError('isolated cleanup')))
            child_factory.calls=0
            with patch('app.parsing.pipeline.ParsingPipeline',side_effect=child_factory), \
                 patch('app.parsing.pipeline.resolve_parse_fields',side_effect=lambda result,**kw:{**result,'field_resolution':{}}):
                result=pipeline.parse(uploads)
        self.assertEqual(len(result['documents']),2)
        self.assertEqual(result['documents'][0]['parse_error']['code'],'DOCUMENT_PARSE_FAILED')
        self.assertEqual(result['documents'][1]['fields'],first['fields'])
        self.assertEqual(result['documents'][1]['cleanup_diagnostics'][0]['code'],'PARSER_CLOSE_FAILED')

    def test_identical_uploads_wait_for_cache_and_do_not_repeat_ocr(self):
        calls=[]
        first=deepcopy(receipt()['documents'][0]);first['issues']=[]
        def parse_document(pipeline,path,filename,pdf_url=None,type_code=None):
            calls.append(filename)
            time.sleep(.01)
            return {**deepcopy(first),'source_filename':filename}
        with tempfile.TemporaryDirectory() as folder:
            paths=[Path(folder)/f'{index}.pdf' for index in range(2)]
            for path in paths:path.write_bytes(b'identical source')
            uploads=[dict(path=str(path),filename=path.name,type_code=first['type_code'],
                          source_sha256='same content hash') for path in paths]
            cfg=ParserSettings(_env_file=None,result_cache_enabled=True,result_cache_dir=str(Path(folder)/'cache'))
            with patch('app.parsing.pipeline.RoutedOcrProvider',return_value=object()), \
                 patch('app.parsing.pipeline.OpenAICompatibleVisionProvider',return_value=object()), \
                 patch.object(ParsingPipeline,'parse_document',parse_document):
                result=ParsingPipeline(cfg,business_runner=lambda *_:{'items':[],'model_trace':[]}).parse(uploads)
        self.assertEqual(len(calls),1)
        self.assertEqual(sorted(group['cache_reused'] for group in result['parsing_execution']['groups']),[False,True])


if __name__=='__main__':unittest.main()
