from dataclasses import asdict
import hashlib
import tempfile
from pathlib import Path
import unittest

import pypdfium2 as pdfium
from app.parsing.cache import ResultCache, context_version
from app.parsing.config import ParserSettings
from app.parsing.contracts import Block
from app.parsing.preprocess import render_selected_pages
from app.routers.light_source_reuse import source_reply


class LightSourceRouteTests(unittest.TestCase):
    def test_original_digest_complete_page_and_geometry_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); original=root/'original.pdf'
            with pdfium.PdfDocument.new() as pdf:
                page=pdf.new_page(100,200);page.close();pdf.save(original)
            raw=original.read_bytes()
            page=render_selected_pages(original,[1],ParserSettings(_env_file=None))[0][0]
            source_hash=hashlib.sha256(raw).hexdigest()
            block=Block('p1b1','Literal fixture source',[.1,.2,.8,.3],None,'textin_sdk')
            ResultCache(root_dir=root/'cache').store_ocr_pages(dict(schema='normalized-ocr-pages/1',source_sha256=source_hash,
                source_version='normalized-ocr-pages/1:textin:source-v1',page_map={'1':1},pages=[dict(number=1,width=page.width,height=page.height,
                image_sha256=hashlib.sha256(page.image).hexdigest(),blocks=[asdict(block)],errors=[])]),
                provenance={'kind':'pipeline_ocr_or_native','ocr_provider':'textin'})
            original_source=dict(source_sha256=source_hash,type_code='OLD_SOURCE_TYPE',page_count=1,
                ocr_text_pages=[dict(page=1,text=block.text,blocks=[asdict(block)])],
                fields=[dict(key='old_source_key',candidates=[dict(method='vision',raw_value='original extraction')])],
                visual_observations=[dict(page=1,source='stored visual source')],structure_attempts=[])
            cfg=ParserSettings(_env_file=None)
            version=context_version(cfg,'loan-fields/test','OLD_SOURCE_TYPE')
            ResultCache(root_dir=root/'cache').store(source_hash,'textin','source-vision',version,original_source)
            result=source_reply(raw,1,[root/'cache'])
            self.assertTrue(result['hit']);self.assertTrue(result['original_images_verified'])
            self.assertEqual(result['page']['blocks'],[asdict(block)])
            self.assertEqual(result['geometry_level'],'block_only')
            self.assertFalse(result['raw_receipts_available'])
            self.assertFalse(result['complete_source'])
            self.assertEqual(result['completeness_gaps'],['source_geometry_missing','raw_receipts_missing','full_parse_layer_compatibility_not_verified'])
            self.assertNotIn('fields',result);self.assertNotIn('findings',result)
            self.assertEqual(result['parser_source_artifacts'][0]['source_artifact'],original_source)
            self.assertTrue(result['source_layers']['visual_field_candidates'])
            self.assertTrue(result['source_layers']['visual_observations'])
            self.assertFalse(source_reply(raw,1,[root/'empty'])['hit'])
