"""Original page identity through one-image TextIn calls; all IO is isolated."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from app.parsing.config import ParserSettings
from app.parsing.contracts import Page, ParseError
from app.parsing.providers import RoutedOcrProvider, TextInSdkProvider


def element(number, text='isolated source text'):
    return SimpleNamespace(text=text, page_number=number,
        coordinates=[.1,.2,.5,.2,.5,.3,.1,.3], metadata=None, char_details=None,
        objects=[{'type':'checkbox','coordinates':[.6,.2,.65,.2,.65,.25,.6,.25]}])


class TextInImagePageMappingTests(unittest.TestCase):
    def setUp(self):
        for target in ('socket.socket.connect', 'socket.socket.connect_ex',
                       'socket.create_connection', 'subprocess.Popen', 'sqlite3.connect'):
            guard=patch(target,side_effect=AssertionError('OFFLINE_TEXTIN_PAGE_MAPPING'))
            guard.start();self.addCleanup(guard.stop)
        self.cfg=ParserSettings(_env_file=None,ocr_provider='textin',textin_upload_authorized=True)

    def provider(self, numbers):
        calls=[]
        def run(*,file,filename,config):
            calls.append((filename,file.read()))
            return SimpleNamespace(elements=[element(number) for number in numbers])
        provider=TextInSdkProvider(self.cfg,client=SimpleNamespace(parse=SimpleNamespace(run=run)))
        # SDK config does not affect source numbering; avoid an optional SDK dependency.
        provider._parse_config=lambda:object()
        return provider,calls

    def test_one_image_local_page_one_maps_to_original_page_seven(self):
        provider,calls=self.provider([1])
        original=Page(7,100,100,b'original-page-seven')
        blocks=provider.analyze(original)
        self.assertEqual([block.id for block in blocks],['p7b0'])
        self.assertEqual(original.inline_objects[0].id,'p7o0')
        self.assertEqual(original.inline_objects[0].parent_block_id,'p7b0')
        self.assertEqual(calls,[('page-7.png',b'original-page-seven')])

    def test_mixed_pdf_second_page_does_not_fall_back_after_successful_image_ocr(self):
        provider,calls=self.provider([1])
        fallback_calls=[]
        def fallback(page):
            fallback_calls.append(page.number)
            raise ParseError('OCR_NOT_CONFIGURED')
        router=RoutedOcrProvider(self.cfg,primary=provider,fallback=SimpleNamespace(analyze=fallback))
        native=Page(1,100,100,b'native',needs_ocr=False)
        scanned=Page(2,100,100,b'scanned')
        outcome=router.analyze_pages(Path('isolated-mixed.pdf'),[native,scanned])
        self.assertIsInstance(outcome[2],list)
        self.assertEqual(outcome[2][0].id,'p2b0')
        self.assertEqual(fallback_calls,[])
        self.assertEqual(calls,[('page-2.png',b'scanned')])
        self.assertEqual(scanned.ocr_provider_attempts,[{'provider':'textin_sdk','status':'completed'}])

    def test_whole_document_preserves_distinct_original_page_numbers(self):
        provider,calls=self.provider([1,2])
        with tempfile.TemporaryDirectory() as folder:
            original=Path(folder)/'whole.pdf';original.write_bytes(b'whole-original')
            pages=[Page(1,100,100,b'first'),Page(2,100,100,b'second')]
            outcome=provider.analyze_document(original,pages)
        self.assertEqual({number:blocks[0].id for number,blocks in outcome.items()},{1:'p1b0',2:'p2b0'})
        self.assertEqual([page.inline_objects[0].id for page in pages],['p1o0','p2o0'])
        self.assertEqual(calls,[('whole.pdf',b'whole-original')])

    def test_unrelated_image_page_number_is_not_silently_adopted(self):
        provider,_=self.provider([9])
        with self.assertRaisesRegex(ParseError,'TEXTIN_INVALID_PAGE'):
            provider.analyze(Page(7,100,100,b'original-page-seven'))

    def test_missing_image_page_number_keeps_existing_original_page_fallback(self):
        provider,_=self.provider([None])
        self.assertEqual(provider.analyze(Page(7,100,100,b'original-page-seven'))[0].id,'p7b0')

    def test_boolean_page_number_is_not_treated_as_local_page_one(self):
        provider,_=self.provider([True])
        with self.assertRaisesRegex(ParseError,'TEXTIN_INVALID_PAGE'):
            provider.analyze(Page(7,100,100,b'original-page-seven'))

    def test_first_page_image_keeps_existing_block_identity(self):
        provider,_=self.provider([1])
        self.assertEqual(provider.analyze(Page(1,100,100,b'original-page-one'))[0].id,'p1b0')


if __name__=='__main__':
    unittest.main()
