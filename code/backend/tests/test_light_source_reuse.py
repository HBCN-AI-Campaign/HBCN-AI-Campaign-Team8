"""Offline source reuse contracts; no provider calls or business fixture answers."""
from copy import deepcopy
from dataclasses import asdict
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from app.parsing.cache import ResultCache, file_digest
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block, Page
from app.parsing.pipeline import ParsingPipeline


class LightSourceReuseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name); self.original = self.root / 'original.pdf'
        self.original.write_bytes(b'isolated source bytes; not a real PDF')
        self.digest = file_digest(self.original)
        self.cache = ResultCache(root_dir=self.root / 'cache')
        self.page = Page(1, 100, 200, b'original-rendered-image')
        self.block = Block('p1b1', 'complete literal source text', [.1, .2, .8, .3], .99,
            'textin_sdk', source_geometry={'coordinates': [10, 40, 80, 60], 'chars': []})
        self.record = dict(schema='normalized-ocr-pages/1', source_sha256=self.digest,
            source_version='normalized-ocr-pages/1:textin:source-v1', page_map={'1': 1},
            pages=[dict(number=1,width=100,height=200,
                image_sha256=hashlib.sha256(self.page.image).hexdigest(), blocks=[asdict(self.block)],
                inline_objects=[], inline_object_warnings=['LITERAL_ANNOTATION'], errors=[])])

    def store(self, record=None, provenance=None):
        return self.cache.store_ocr_pages(record or self.record,
            provenance=provenance or {'kind':'pipeline_ocr_or_native','ocr_provider':'textin'})

    def test_compatible_source_preserves_complete_geometry_and_images_without_working_values(self):
        polluted = {**self.record, 'fields': [{'key':'working','value':'human edit'}],
            'findings': [{'rule_id':'not-shared'}]}
        self.store(polluted)
        self.assertNotIn('fields', self.cache.load_ocr_pages(self.digest, 1))
        self.assertNotIn('findings', self.cache.load_ocr_pages(self.digest, 1))
        source = self.cache.load_source_pages(self.digest, [self.page], 'textin')
        self.assertEqual(source['pages'], self.record['pages'])
        self.assertTrue(source['compatibility']['original_images_verified'])
        self.assertNotIn('fields', source); self.assertNotIn('findings', source)
        source['pages'][0]['blocks'][0]['text'] = 'task-local edit'
        self.assertEqual(self.cache.load_source_pages(self.digest,[self.page],'textin')['pages'][0]['blocks'][0]['text'], self.block.text)

    def test_changed_original_provider_version_render_or_page_count_never_hits(self):
        self.store()
        self.assertIsNone(self.cache.load_source_pages('0'*64,[self.page],'textin'))
        self.assertIsNone(self.cache.load_source_pages(self.digest,[self.page],'paddle'))
        self.assertIsNone(self.cache.load_source_pages(self.digest,[],'textin'))
        changed = deepcopy(self.page); changed.image = b'other-image'
        self.assertIsNone(self.cache.load_source_pages(self.digest,[changed],'textin'))
        changed = deepcopy(self.record); changed['source_version'] += '-incompatible'
        self.store(changed)
        self.assertIsNone(self.cache.load_source_pages(self.digest,[self.page],'textin',explicit_legacy=True))

    def test_legacy_known_writer_uses_evidence_not_a_forced_fresh_ocr(self):
        legacy = deepcopy(self.record); legacy.pop('source_version')
        self.store(legacy)
        source = self.cache.load_source_pages(self.digest,[self.page],'textin')
        self.assertEqual(source['compatibility']['basis'],'pipeline_provider_and_complete_pages')
        self.assertIsNone(self.cache.load_source_pages(self.digest,[self.page],'paddle'))
        self.store(legacy,{'kind':'historical_import'})
        self.assertIsNone(self.cache.load_source_pages(self.digest,[self.page],'textin'))
        self.assertIsNotNone(self.cache.load_source_pages(self.digest,[self.page],'textin',explicit_legacy=True))

    def test_pipeline_reuses_same_source_but_calls_each_business_definition(self):
        self.store(); calls = []
        class Semantic:
            def extract(self,pages,tcode,specs,*,visual):
                calls.append((tcode,[s['key'] for s in specs],visual)); return []
        ocr = Mock(); ocr.analyze_pages.side_effect = AssertionError('OCR_MUST_NOT_RUN')
        ocr.analyze.side_effect = AssertionError('OCR_MUST_NOT_RUN')
        cfg = ParserSettings(_env_file=None,result_cache_dir=str(self.cache.root),
            regional_retry_pages=0,visual_correction_fields=0)
        definitions = [('LOAN_SOURCE','loan_only'), ('GUARANTEE_SOURCE','guarantee_only')]
        results = []
        for tcode,key in definitions:
            definition = {'document_types':[{'code':tcode,'label':tcode,'fields':[
                {'key':key,'label':key,'data_type':'text','required':False}]}]}
            pipeline = ParsingPipeline(cfg,ocr=ocr,semantic=Semantic())
            pipeline.review_definition = definition
            with patch('app.parsing.pipeline.prepare',return_value=[deepcopy(self.page)]):
                result = pipeline.parse_document(self.original,'source.pdf',type_code=tcode)
            result['ocr_cache'] = pipeline._ocr_cache_audit
            results.append(result)
        self.assertEqual([r['fields'][0]['key'] for r in results],['loan_only','guarantee_only'])
        self.assertEqual(results[0]['ocr_text_pages'],results[1]['ocr_text_pages'])
        self.assertTrue(all(r['ocr_cache']['reused'] for r in results))
        self.assertEqual({item[0] for item in calls},{'LOAN_SOURCE','GUARANTEE_SOURCE'})
        results[0]['fields'][0]['value'] = 'manual loan edit'
        self.assertIsNone(results[1]['fields'][0]['value'])
        ocr.analyze.assert_not_called(); ocr.analyze_pages.assert_not_called()


if __name__ == '__main__': unittest.main()
