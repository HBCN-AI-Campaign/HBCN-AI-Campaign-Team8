"""Isolated progress receipts; no OCR, model, database, or website calls."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.parsing import jobs
from app.parsing.config import ParserSettings
from app.parsing.pipeline import ParsingPipeline
from tests.test_parsing_result_cache import fake_document


class ParsingLiveProgressTests(unittest.TestCase):
    def test_handler_preserves_filename_for_nested_page_callbacks_and_counts_completed_files(self):
        class Pipeline:
            def __init__(self, *, progress):
                self.progress=progress

            def parse(self, uploads, run_id):
                for index, item in enumerate(uploads):
                    self.progress(stage='document',filename=item['filename'],completed_documents=index)
                    self.progress(stage='terms',page=2,total_pages=8)
                    self.progress(stage='document_done',filename=item['filename'],completed_documents=index+1)
                self.progress(stage='field_resolution',completed_documents=len(uploads))
                return {'documents':[]}

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'source.pdf'
            source.write_bytes(b'isolated')
            uploads=[{'filename':name,'pdf_url':'unused','source_sha256':'synthetic'}
                     for name in ['授信函.pdf','支付指令.pdf']]
            with patch.object(jobs,'_material_path',return_value=source), \
                 patch('app.parsing.cache.file_digest',return_value='synthetic'), \
                 patch.object(jobs,'ParsingPipeline',Pipeline), \
                 patch('app.execution.progress.report_progress') as report:
                result=jobs._execute({'id':'a'*32,'payload':{'uploads':uploads}})
        events=report.call_args_list
        terms=[event for event in events if event.args[0]=='terms']
        self.assertEqual(terms[0].kwargs['completed'],0)
        self.assertEqual(terms[1].kwargs['completed'],1)
        self.assertIn('正在处理第 2/8 页',terms[0].args[1])
        self.assertEqual(terms[0].kwargs['active'][0]['materials'],['授信函.pdf'])
        self.assertEqual(terms[1].kwargs['active'][0]['materials'],['支付指令.pdf'])
        self.assertEqual(events[-1].args[0],'parsing_save')
        self.assertEqual(events[-1].kwargs['completed'],2)
        self.assertEqual(events[-1].kwargs['total'],2)
        self.assertFalse(any('documents' in event.kwargs for event in events))
        self.assertEqual(result,{'documents':[],'parse_run_id':'a'*32})

    def test_parallel_field_groups_keep_their_own_counts_and_file_names(self):
        class Pipeline:
            def __init__(self, *, progress):self.progress=progress
            def parse(self, uploads, run_id):
                self.progress(stage='document_done',completed_documents=2,
                    active_documents=[],last_completed={'id':'2','label':'document_done','materials':['发票.pdf']})
                self.progress(stage='field_resolution',completed_groups=1,total_groups=2,
                    active_documents=[{'id':'1','label':'field_resolution','materials':['合同.pdf']}],
                    last_completed_group={'id':'2','label':'field_resolution','materials':['发票.pdf']})
                return {'documents':[]}
            def close(self):pass
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'source.pdf';source.write_bytes(b'isolated')
            uploads=[{'filename':name,'pdf_url':'unused','source_sha256':'synthetic'}
                     for name in ['合同.pdf','发票.pdf']]
            with patch.object(jobs,'_material_path',return_value=source), \
                 patch('app.parsing.cache.file_digest',return_value='synthetic'), \
                 patch.object(jobs,'ParsingPipeline',Pipeline), \
                 patch('app.execution.progress.report_progress') as report:
                jobs._execute({'id':'a'*32,'payload':{'uploads':uploads}})
        event=next(call for call in report.call_args_list if call.args[0]=='field_resolution_groups')
        self.assertEqual((event.kwargs['completed'],event.kwargs['total']),(1,2))
        self.assertEqual(event.kwargs['active'][0]['materials'],['合同.pdf'])
        self.assertEqual(event.kwargs['active'][0]['label'],'正在核对并整理识别字段')
        self.assertEqual(event.kwargs['last_completed']['materials'],['发票.pdf'])
        self.assertEqual(report.call_args_list[-1].kwargs['completed'],2)

    def test_pipeline_emits_start_and_completion_for_each_file_before_field_resolution(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'source.pdf'
            source.write_bytes(b'isolated')
            uploads=[dict(path=str(source),filename=name,pdf_url='uploads/synthetic/1.pdf')
                     for name in ['合同.pdf','发票.pdf']]
            events=[]
            cfg=ParserSettings(_env_file=None,result_cache_enabled=False)
            pipeline=ParsingPipeline(cfg,ocr=object(),semantic=object(),
                progress=lambda **event:events.append(event),
                business_runner=lambda kind,payload:{'items':[],'model_trace':[]})
            def parse_document(path,filename,pdf_url=None,type_code=None):
                if filename=='发票.pdf':
                    raise RuntimeError('isolated file failure')
                return fake_document(filename,pdf_url)
            with patch.object(pipeline,'parse_document',side_effect=parse_document), \
                 patch('app.parsing.facility.analyze_facility',return_value={
                     'status':'needs_review','issues':[],'borrowers':[],'allocations':[],
                     'selected_borrower_id':None,'selected_allocation_id':None}):
                result=pipeline.parse(uploads,run_id='a'*32)
        self.assertEqual([event['stage'] for event in events[:5]],
            ['document','document_done','document','document_done','field_resolution'])
        self.assertEqual([event['completed_documents'] for event in events[:5]],[0,1,1,2,2])
        self.assertEqual(events[-1]['completed_groups'],2)
        self.assertEqual(len(result['documents']),2)
        self.assertIn('parse_error',result['documents'][1])


if __name__=='__main__':
    unittest.main()
