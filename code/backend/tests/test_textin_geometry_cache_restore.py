"""Single-cache reconstruction and normal cache-read seam, with network denied."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from app.parsing.cache import ResultCache, context_version, file_digest
from app.parsing.config import ParserSettings
from app.parsing.registry import SCHEMA_VERSION
from app.parsing.rule_fields import RULE_FIELD_SCHEMA_VERSION
from app.parsing.original_text_context import original_text_context
from app.parsing.pipeline import ParsingPipeline, _bind_evidence_locations
from app.business_review.c1 import _annotate_evidence_refs
from scripts.restore_textin_source_geometry import restore_record
from tests.test_parsing_textin_source_geometry import element, cell


class CacheGeometryRestoreTests(unittest.TestCase):
    def setUp(self):
        for name in ('socket.socket.connect','socket.socket.connect_ex','subprocess.Popen'):
            guard=patch(name,side_effect=AssertionError('OFFLINE_ONLY'));guard.start();self.addCleanup(guard.stop)
        self.sha='a'*64
        self.record={'digest':self.sha,'ocr_provider':'textin','vision_model':'qwen3.8-flash',
            'schema_version':'unchanged-context','run_id':'actual-origin',
            'document':{'source_sha256':self.sha,'page_count':1,'type_code':'PAYMENT_INSTRUCTION',
                'doc_code':'PI','pdf_file':'/old.pdf','fields':[], 'issues':[],
                'source_context':{'old_input_context':'do not modify'},'prior_analyses':{'value':'do not modify'}}}
        self.summary={'source_sha256':self.sha,'uploaded_pdf_sha256':self.sha,
                      'success':True,'original_pages':[1]}
        self.response={'elements':[element()]}

    def test_only_page_source_changes_and_original_record_is_untouched(self):
        original=deepcopy(self.record)
        restored=restore_record(self.record,self.response,self.summary,self.sha,1)
        self.assertEqual(self.record,original)
        expected=deepcopy(original);expected['document']['ocr_text_pages']=restored['document']['ocr_text_pages']
        self.assertEqual(restored,expected)
        self.assertEqual(restored['document']['ocr_text_pages'][0]['blocks'][0]['source_geometry']['cells'][0],cell())

    def test_wrong_original_receipt_provider_or_incomplete_page_map_is_rejected(self):
        for section,key,value in [('record','digest','b'*64),('summary','source_sha256','b'*64),
             ('summary','uploaded_pdf_sha256','b'*64),('summary','success',False),
             ('summary','original_pages',[2]),('record','ocr_provider','paddle')]:
            record,summary=deepcopy(self.record),deepcopy(self.summary)
            (record if section=='record' else summary)[key]=value
            with self.assertRaisesRegex(ValueError,'SAME_ORIGINAL'):
                restore_record(record,self.response,summary,self.sha,1)

    def test_existing_genuine_geometry_cannot_be_overwritten(self):
        restored=restore_record(self.record,self.response,self.summary,self.sha,1)
        with self.assertRaisesRegex(ValueError,'ALREADY_HAS_GEOMETRY'):
            restore_record(restored,self.response,self.summary,self.sha,1)

    def test_empty_or_missing_raw_page_cannot_be_filled_from_summary(self):
        for count,response in ((1,{'elements':[]}),(2,self.response)):
            record=deepcopy(self.record);record['document']['page_count']=count
            summary={**self.summary,'original_pages':list(range(1,count+1))}
            with self.assertRaisesRegex(ValueError,'INCOMPLETE_RECEIPT_PAGES'):
                restore_record(record,response,summary,self.sha,count)

    def test_normal_cache_upload_reads_restored_source_without_ocr_or_model(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);original=root/'original.pdf';original.write_bytes(b'isolated-original')
            sha=file_digest(original)
            cfg=ParserSettings(_env_file=None,ocr_provider='textin',vision_model='qwen3.8-flash',
                               result_cache_enabled=True,result_cache_dir=str(root/'cache'))
            version=context_version(cfg,SCHEMA_VERSION+':'+RULE_FIELD_SCHEMA_VERSION,'PAYMENT_INSTRUCTION')
            record=deepcopy(self.record);record['digest']=record['document']['source_sha256']=sha
            record['schema_version']=version
            summary={**self.summary,'source_sha256':sha,'uploaded_pdf_sha256':sha}
            restored=restore_record(record,self.response,summary,sha,1)
            cache=ResultCache(root_dir=root/'cache')
            cache.store(sha,'textin',cfg.vision_model,version,restored['document'],'actual-origin')
            forbidden=SimpleNamespace(analyze=lambda *a: self.fail('Unexpected OCR'),
                                      extract=lambda *a,**k:self.fail('Unexpected model'))
            pipeline=ParsingPipeline(cfg,ocr=forbidden,semantic=forbidden)
            read=pipeline._parse_upload({'path':original,'filename':'payment.pdf',
                                        'pdf_url':'/new-original.pdf','type_code':'PAYMENT_INSTRUCTION'},'new-controlled-run')
            self.assertTrue(read['cache']['reused'])
            self.assertEqual(read['cache']['from_run_id'],'actual-origin')
            self.assertEqual(read['source_context'],record['document']['source_context'])
            ref={'doc_code':'PI','page':1,'text':'AB'}
            self.assertEqual(_bind_evidence_locations(read,[ref])[0]['precision'],'character')
            # Same adapter used by normal task creation to form its new receipt.
            read['source_context']=original_text_context(sha,read['ocr_text_pages'],1)
            row=_annotate_evidence_refs([ref],[read])[0]
            self.assertEqual(row['source']['source_sha256'],sha)
            self.assertEqual(row['source']['cell_id'],'cell-a')


if __name__=='__main__':
    unittest.main()
