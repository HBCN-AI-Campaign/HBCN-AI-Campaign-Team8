import unittest,tempfile,json
from pathlib import Path
from copy import deepcopy
from dataclasses import asdict
from unittest.mock import patch,Mock
import pypdfium2
from app.parsing.cache import ResultCache,file_digest
from app.parsing.contracts import Block,Page,ParseError
from app.parsing.config import ParserSettings
from app.parsing.pipeline import ParsingPipeline
from tests.test_parsing_result_cache import run_parse,counting_document

class OcrOnlyCacheTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.pdf=self.root/'original.pdf'
        pdf=pypdfium2.PdfDocument.new();pdf.new_page(100,100);pdf.save(str(self.pdf));pdf.close()
        self.sha=file_digest(self.pdf);self.cache=ResultCache(False,self.root/'cache')
        self.record=dict(schema='normalized-ocr-pages/1',source_sha256=self.sha,page_map={'1':1},
            pages=[dict(number=1,width=100,height=100,blocks=[asdict(Block('b','literal OCR',None,None,'textin_sdk'))],
                        errors=[],inline_objects=[],inline_object_warnings=[])])
    def store(self):
        return self.cache.store_ocr_pages(self.record,provenance={'kind':'historical_normalized','artifact_sha256':'a'*64})
    def test_roundtrip_independent_ai_switch_preserves_literal_blocks(self):
        self.store();loaded=self.cache.require_ocr_pages(self.pdf)
        self.assertEqual(loaded['pages'],self.record['pages']);self.assertEqual(loaded['provenance']['kind'],'historical_normalized')
        self.assertIsNone(self.cache.load_ocr_pages('b'*64,1));self.assertIsNone(self.cache.load_ocr_pages(self.sha,2))
    def test_corrupt_wrong_sha_empty_missing_duplicate_pages_do_not_hit(self):
        for mutate in [lambda r:r.update(source_sha256='b'*64),lambda r:r.update(pages=[]),
                       lambda r:r['pages'][0].update(blocks=[]),lambda r:r.update(page_map={'1':2}),
                       lambda r:r['pages'].append(deepcopy(r['pages'][0])),lambda r:r['pages'][0].update(errors=['failed'])]:
            self.store();bad=deepcopy(self.record);mutate(bad)
            (self.cache.root/'normalized_ocr'/(self.sha+'.json')).write_text(json.dumps({**bad,'provenance':{'kind':'historical_normalized'}}))
            with self.assertRaisesRegex(ParseError,'OCR_CACHE_REQUIRED'):self.cache.require_ocr_pages(self.pdf)
    def test_fresh_ai_is_per_upload_not_global_result_cache_disable(self):
        cfg=ParserSettings(_env_file=None,result_cache_dir=str(self.cache.root))
        item=dict(path=str(self.pdf),filename='提款指令.pdf',pdf_url='uploads/a/1.pdf')
        count,fake=counting_document()
        run_parse(cfg,[item],fake,'a'*32)
        fresh=run_parse(cfg,[{**item,'parsing_options':{'fresh_ai':True}}],fake,'b'*32)
        run_parse(cfg,[item],fake,'c'*32)
        self.assertEqual(count['calls'],2)
        self.assertEqual(fresh['documents'][0]['ai_cache_policy'],'fresh')
        self.assertNotIn('cache',fresh['documents'][0])
    def test_pipeline_cached_ocr_still_executes_text_vision_structure_terms_and_sdk(self):
        self.store();calls=[]
        class Semantic:
            def extract(self,pages,tcode,specs,*,visual):calls.append('vision' if visual else 'text');return []
        ocr=Mock();ocr.analyze.side_effect=AssertionError('NO_OCR');ocr.analyze_pages.side_effect=AssertionError('NO_OCR')
        cfg=ParserSettings(_env_file=None,result_cache_dir=str(self.cache.root),regional_retry_pages=0,visual_correction_fields=0)
        pipeline=ParsingPipeline(cfg,ocr=ocr,semantic=Semantic(),business_runner=lambda k,p: calls.append('sdk') or {'items':[]})
        page=Page(1,100,100,b'real-image-placeholder')
        def records(*args,**kwargs):calls.append('structure');return [],[]
        def terms(*args,**kwargs):calls.append('terms');return dict(key='facility_terms',status='missing',row_results=[],required=False,value=None,issues=[]),[]
        with patch('app.parsing.pipeline.prepare',return_value=[page]),patch('app.parsing.pipeline.extract_structures',side_effect=records),patch('app.parsing.pipeline.extract_terms',side_effect=terms):
            result=pipeline.parse([dict(path=str(self.pdf),filename='授信函.pdf',type_code='FACILITY_LETTER',
                                       parsing_options={'fresh_ai':True,'require_cached_ocr':True})])
        for stage in ('text','vision','structure','terms','sdk'):self.assertIn(stage,calls)
        self.assertEqual(page.blocks[0].text,'literal OCR');ocr.analyze_pages.assert_not_called();ocr.analyze.assert_not_called()
        self.assertNotIn('parse_error',result['documents'][0],str(result['documents'][0].get('parse_error')));self.assertTrue(result['documents'][0]['ocr_cache']['reused'])
    def test_strict_batch_preflights_all_before_any_document_or_provider(self):
        self.store();other=self.root/'other.pdf';other.write_bytes(self.pdf.read_bytes()+b'changed')
        pipeline=ParsingPipeline(ParserSettings(_env_file=None,result_cache_dir=str(self.cache.root)),ocr=Mock(),semantic=Mock())
        with patch.object(pipeline,'_parse_upload') as parse:
            with self.assertRaisesRegex(ParseError,'OCR_CACHE_REQUIRED'):
                pipeline.parse([dict(path=str(p),parsing_options={'require_cached_ocr':True}) for p in (self.pdf,other)])
            parse.assert_not_called()
    def test_options_persist_in_portable_worker_manifest_and_identity(self):
        from app.parsing.jobs import upload_manifest,material_version
        item=dict(path=str(self.pdf),filename='test.pdf',pdf_url='uploads/a/test.pdf',parsing_options={'fresh_ai':True,'require_cached_ocr':True})
        with patch('app.parsing.jobs._material_path',return_value=self.pdf.resolve()):manifest=upload_manifest([item])
        self.assertEqual(manifest[0]['parsing_options'],item['parsing_options'])
        self.assertNotEqual(material_version(manifest),material_version([{k:v for k,v in manifest[0].items() if k!='parsing_options'}]))

    def test_normal_http_entry_preserves_flags_and_rejects_missing_cache_before_queue(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from fastapi import HTTPException
        from app.routers.parsing import create_run
        saved=[dict(path=str(self.pdf),filename='test.pdf',pdf_url='uploads/a/test.pdf')]
        cfg=ParserSettings(_env_file=None,result_cache_dir=str(self.cache.root))
        kwargs=dict(files=[],document_types=None,create_task=False,upload_id=None,
            customer_no=None,customer_name_zh=None,customer_name_en=None,
            association_confirmation_required=True,fresh_ai=True,require_cached_ocr=True,user=SimpleNamespace(id=1))
        with patch('app.routers.parsing.save_uploads',new=AsyncMock(side_effect=lambda *a:deepcopy(saved))), \
             patch('app.parsing.config.get_settings',return_value=cfg), \
             patch('app.parsing.jobs.submit',return_value='a'*32) as submit, \
             patch('app.parsing.jobs.read_run',return_value={'state':'queued'}), \
             patch('app.routers.parsing._remove_batch') as cleanup:
            with self.assertRaises(HTTPException) as denied:asyncio.run(create_run(**kwargs))
            self.assertEqual(denied.exception.status_code,409);submit.assert_not_called();cleanup.assert_called_once()
            self.store()
            # The normal manifest write is local to the synthetic batch folder.
            result=asyncio.run(create_run(**kwargs))
            self.assertEqual(result['state'],'queued')
            self.assertEqual(submit.call_args.args[0][0]['parsing_options'],{'fresh_ai':True,'require_cached_ocr':True})
            # Omitted new arguments are unresolved Form objects for direct calls;
            # they must never activate a fresh/strict policy.
            del kwargs['fresh_ai'];del kwargs['require_cached_ocr']
            with patch.object(ResultCache,'require_ocr_pages',side_effect=AssertionError('ordinary request')):
                asyncio.run(create_run(**kwargs))
            self.assertNotIn('parsing_options',submit.call_args.args[0][0])

    def test_registered_worker_passes_persisted_options_into_pipeline(self):
        from app.parsing import jobs
        options={'fresh_ai':True,'require_cached_ocr':True}
        pipeline=Mock();pipeline.parse.return_value={'documents':[]}
        execution={'id':'a'*32,'payload':{'uploads':[dict(filename='test.pdf',pdf_url='uploads/a/test.pdf',
            source_sha256=self.sha,parsing_options=options)]}}
        with patch('app.parsing.jobs._material_path',return_value=self.pdf), \
             patch('app.parsing.jobs.ParsingPipeline',return_value=pipeline), \
             patch('app.execution.progress.report_progress'):
            jobs._execute(execution)
        self.assertEqual(pipeline.parse.call_args.args[0][0]['parsing_options'],options)
        pipeline.close.assert_called_once()

if __name__=='__main__':unittest.main()
