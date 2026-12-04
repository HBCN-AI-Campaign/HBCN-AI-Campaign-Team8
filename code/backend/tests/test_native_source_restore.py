from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import pdfplumber

from app.parsing.native_source import restore_native_page
from app.parsing.source_geometry import locate_quote
from app.parsing.cache import ResultCache, context_version
from app.parsing.config import ParserSettings
from app.parsing.preprocess import render_selected_pages
from app.routers.light_source_reuse import source_reply
import hashlib


class NativeSourceRestoreTest(unittest.TestCase):
    def fixture(self, path):
        stream=b'BT /F1 12 Tf 20 100 Td (ALPHA BETA) Tj ET'
        objects=[b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                 b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
                 b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
                 b'<< /Length '+str(len(stream)).encode()+b' >>\nstream\n'+stream+b'\nendstream']
        data=b'%PDF-1.4\n';offsets=[]
        for index,obj in enumerate(objects,1):
            offsets.append(len(data));data+=str(index).encode()+b' 0 obj\n'+obj+b'\nendobj\n'
        xref=len(data);data+=b'xref\n0 6\n0000000000 65535 f \n'
        data+=b''.join(f'{n:010d} 00000 n \n'.encode() for n in offsets)
        data+=b'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n'+str(xref).encode()+b'\n%%EOF\n'
        path.write_bytes(data)
        with pdfplumber.open(path) as pdf:
            p=pdf.pages[0]
            return [dict(id=f'p1b{i}',text=w['text'],method='pdf_text',score=1.0,
                         bbox=[w['x0']/p.width,w['top']/p.height,w['x1']/p.width,w['bottom']/p.height])
                    for i,w in enumerate(p.extract_words())]

    def test_real_glyphs_restore_and_support_partial_quote(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'native.pdf';blocks=self.fixture(path);before=deepcopy(blocks)
            result=restore_native_page(path,1,blocks)
            self.assertTrue(result['word_text_and_box_match']);self.assertEqual(result['glyph_count'],9)
            self.assertEqual(before,blocks)
            sources=[dict(page=1,block_id=b['id'],**{k:v for k,v in b.items() if k!='id'}) for b in result['blocks']]
            ref=locate_quote(sources,'LPH',1,{'block_id':'p1b0'})
            self.assertEqual(ref['precision'],'character');self.assertEqual(ref['text_range'],[1,4])
            self.assertGreater(ref['bbox'][0],blocks[0]['bbox'][0]);self.assertLess(ref['bbox'][2],blocks[0]['bbox'][2])

    def test_changed_text_box_and_non_native_source_are_not_restored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'native.pdf';blocks=self.fixture(path)
            for key,value in [('text','other'),('bbox',[0,0,.5,.5]),('method','textin_sdk')]:
                wrong=deepcopy(blocks);wrong[0][key]=value
                self.assertIsNone(restore_native_page(path,1,wrong))

    def test_native_source_reply_preserves_old_fields_only_as_archived_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);path=root/'native.pdf';blocks=self.fixture(path)
            digest=hashlib.sha256(path.read_bytes()).hexdigest()
            cfg=ParserSettings(_env_file=None);rendered=render_selected_pages(path,[1],cfg)[0][0]
            cache=ResultCache(root_dir=root/'cache')
            cache.store_ocr_pages(dict(schema='normalized-ocr-pages/1',source_sha256=digest,
                page_map={'1':1},pages=[dict(number=1,width=rendered.width,height=rendered.height,blocks=blocks,errors=[])]),
                provenance={'kind':'pipeline_ocr_or_native','ocr_provider':'textin'})
            doc=dict(source_sha256=digest,type_code='OLD',page_count=1,
                ocr_text_pages=[dict(page=1,blocks=blocks)],fields=[{'key':'prior_business_field','value':'source only'}])
            cache.store(digest,'textin','prior-vision',context_version(cfg,'test','OLD'),doc)
            result=source_reply(path.read_bytes(),1,[root/'cache'])
            self.assertEqual(result['source_kind'],'native_pdf');self.assertTrue(result['complete_source'])
            self.assertEqual(result['raw_receipts_status'],'not_applicable')
            self.assertFalse(result['original_images_verified'])
            self.assertEqual(result['parser_source_artifacts'][0]['source_artifact'],doc)
            self.assertNotIn('fields',result)
            self.assertFalse(result['provenance']['ocr_executed'])
