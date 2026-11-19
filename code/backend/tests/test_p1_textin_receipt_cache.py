"""OCR receipt geometry survives normalization and same-original cache reuse."""
from copy import deepcopy
from pathlib import Path
from io import BytesIO
import hashlib
import json
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from app.parsing.cache import ResultCache
from app.parsing.config import ParserSettings
from app.parsing.contracts import Page
from app.parsing.providers import TextInSdkProvider
from app.parsing.source_geometry import block_source, locate_quote
from tests.test_parsing_textin_source_geometry import cell, element


class TextInReceiptCacheTests(unittest.TestCase):
    def parse_fake(self, folder, response, *, page=1, image=False):
        cfg = ParserSettings(_env_file=None, result_cache_dir=folder)
        client = SimpleNamespace(parse=SimpleNamespace(run=lambda **kwargs: response))
        provider = TextInSdkProvider(cfg, client=client)
        with patch.object(provider, '_parse_config', return_value=None), \
                patch('socket.socket.connect', side_effect=AssertionError('OFFLINE_ONLY')):
            return provider._parse(BytesIO(b'actual-input-bytes'), 'source.pdf',
                                   [Page(page,100,100,b'')], single_image=image)

    def test_raw_response_saved_before_later_normalization_failure(self):
        raw = {'elements': [element()], 'unused_provider_audit': {'value': 'kept'}}
        raw['elements'][0]['page_number'] = 99
        sha = hashlib.sha256(b'actual-input-bytes').hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(Exception, 'TEXTIN_INVALID_PAGE'):
                self.parse_fake(folder, raw)
            archived = ResultCache(root_dir=folder).load_ocr_receipts(sha)
            self.assertEqual(len(archived), 1)
            self.assertEqual(archived[0]['response'], raw)
            self.assertEqual(archived[0]['original_pages'], [1])
            self.assertEqual(archived[0]['input_kind'], 'document')
            self.assertFalse(ResultCache(root_dir=folder).load_ocr_receipts('b'*64))

    def test_image_receipt_is_not_reused_as_pdf_and_keeps_page_mapping(self):
        sha = hashlib.sha256(b'actual-input-bytes').hexdigest()
        raw = {'elements': [element()]}
        with tempfile.TemporaryDirectory() as folder:
            self.parse_fake(folder, raw, page=7, image=True)
            self.parse_fake(folder, raw, page=8, image=True)
            cache = ResultCache(root_dir=folder)
            self.assertEqual(cache.load_ocr_receipts(sha), [])
            receipts = cache.load_ocr_receipts(sha, input_kind='image')
            self.assertEqual(sorted(r['original_pages'] for r in receipts), [[7], [8]])
            self.assertTrue(all(r['response'] == raw for r in receipts))

    def test_archive_failure_does_not_block_normalized_ocr(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(ResultCache, 'store_ocr_receipt', side_effect=OSError('disk error')), \
                self.assertLogs('app.parsing.providers', level='WARNING') as warnings:
            blocks = self.parse_fake(folder, {'elements': [element()]})
            self.assertTrue(blocks[1][0].source_geometry['cells'])
        self.assertIn('TEXTIN_RECEIPT_ARCHIVE_FAILED', warnings.output[0])

    def test_corrupted_archive_does_not_return_fabricated_coordinates(self):
        with tempfile.TemporaryDirectory() as folder:
            self.parse_fake(folder, {'elements': [element()]})
            path = next(Path(folder).rglob('*.json'))
            record = json.loads(path.read_text(encoding='utf-8'))
            record['response']['elements'][0]['coordinates'] = [0]*8
            path.write_text(json.dumps(record), encoding='utf-8')
            self.assertEqual(ResultCache(root_dir=folder).load_ocr_receipts(
                hashlib.sha256(b'actual-input-bytes').hexdigest()), [])

    def test_same_sha_cache_hit_restores_geometry_only_in_returned_copy(self):
        sha = hashlib.sha256(b'actual-input-bytes').hexdigest()
        provider = TextInSdkProvider(ParserSettings(_env_file=None), client=object())
        source = block_source(provider.normalize_response({'elements':[element()]},[Page(1,1,1,b'')])[1][0],1)
        old = deepcopy(source);old.pop('source_geometry')
        document = dict(source_sha256=sha,page_count=1,fields=[{'key':'amount','value':'unchanged'}],
                        ocr_text_pages=[{'page':1,'text':'Original full-page text stays', 'blocks':[old]}])
        with tempfile.TemporaryDirectory() as folder:
            cache = ResultCache(root_dir=folder)
            cache.store(sha,'textin','vision','context',document,'old')
            cache.store_ocr_receipt(sha,{'elements':[element()]},[1],input_kind='document')
            record=cache.load(sha,'textin','vision','context')
            reused=cache.reused(record,'new.pdf','/new.pdf')
            self.assertEqual(reused['ocr_text_pages'][0]['blocks'][0]['source_geometry'],source['source_geometry'])
            self.assertEqual(reused['ocr_text_pages'][0]['text'],document['ocr_text_pages'][0]['text'])
            self.assertEqual(reused['fields'],document['fields'])
            self.assertEqual(cache.load(sha,'textin','vision','context')['document'],document)
            self.assertEqual(record['document'],document)

    def test_conflicting_or_image_or_wrong_sha_receipts_do_not_select_first(self):
        sha = 'a'*64
        raw = {'elements':[element()]}
        source = block_source(TextInSdkProvider(ParserSettings(_env_file=None),client=object()).normalize_response(raw,[Page(1,1,1,b'')])[1][0],1)
        source.pop('source_geometry')
        document=dict(source_sha256=sha,page_count=1,ocr_text_pages=[{'page':1,'text':'original', 'blocks':[source]}])
        for kind in ('image','wrong-sha','conflict','incomplete'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as folder:
                cache=ResultCache(root_dir=folder)
                cache.store_ocr_receipt('b'*64 if kind=='wrong-sha' else sha,raw,
                    [2] if kind=='incomplete' else [1],input_kind='image' if kind=='image' else 'document')
                if kind=='conflict':
                    other=deepcopy(raw);other['elements'][0]['table_structure']['cells'][0]['coordinates']=[.1,.1,.5,.1,.5,.5,.1,.5]
                    cache.store_ocr_receipt(sha,other,[1],input_kind='document')
                returned=cache.reused({'digest':sha,'document':document},'new.pdf','/new.pdf')
                self.assertEqual(returned['ocr_text_pages'],document['ocr_text_pages'])

    def test_cell_only_element_survives_normalization_and_cache_reuse(self):
        raw = element([cell()]); raw['text'] = ''
        original = deepcopy(raw)
        provider = TextInSdkProvider(ParserSettings(_env_file=None), client=object())
        with patch('socket.socket.connect', side_effect=AssertionError('OFFLINE_ONLY')):
            blocks = provider.normalize_response({'elements': [raw]}, [Page(1,100,100,b'')])[1]
            source = block_source(blocks[0], 1)
            self.assertEqual(source['text'], 'AB')
            self.assertEqual(source['source_geometry']['cells'][0], raw['table_structure']['cells'][0])
            document = {'doc_code': 'PI', 'source_sha256': 'a'*64,
                        'ocr_text_pages': [{'page': 1, 'blocks': [source]}]}
            expected = locate_quote([source], 'AB', 1)
            with tempfile.TemporaryDirectory() as folder:
                cache = ResultCache(root_dir=folder)
                cache.store('a'*64, 'textin', 'vision', 'context', document, 'origin')
                cached = cache.load('a'*64, 'textin', 'vision', 'context')
                reused = cache.reused(cached, 'new-name.pdf', '/new.pdf')
                self.assertEqual(reused['source_sha256'], 'a'*64)
                self.assertEqual(reused['ocr_text_pages'], document['ocr_text_pages'])
                self.assertEqual(locate_quote(reused['ocr_text_pages'][0]['blocks'], 'AB', 1), expected)
                self.assertEqual(expected['precision'], 'character')
                self.assertIsNone(cache.load('b'*64, 'textin', 'vision', 'context'))
                self.assertEqual(cache.load('a'*64, 'textin', 'vision', 'context')['document'], document)
        self.assertEqual(raw, original)

    def test_missing_outer_text_with_real_cells_is_not_discarded(self):
        raw = element(); raw.pop('text')
        blocks = TextInSdkProvider(ParserSettings(_env_file=None), client=object()).normalize_response(
            {'elements': [raw]}, [Page(1,100,100,b'')])[1]
        self.assertEqual(locate_quote([block_source(blocks[0],1)], 'AB', 1)['precision'], 'character')


if __name__ == '__main__':
    unittest.main()
