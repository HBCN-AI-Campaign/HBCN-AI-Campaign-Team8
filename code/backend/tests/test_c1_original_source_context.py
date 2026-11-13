import copy
import hashlib
from pathlib import Path
import tempfile
import zlib
from types import SimpleNamespace
from unittest.mock import patch

from app.business_review.c1_evidence import authorized_source_context
from app.parsing.original_text_context import original_text_context
from app.business_review.c1 import _source_spans

SHA = 'a' * 64
PAGES = [{'page': 1, 'text': 'first complete page', 'method': 'stored_ocr'},
         {'page': 2, 'text': 'source-only clause not in fields', 'method': 'stored_ocr'}]


def document(receipt=None):
    return SimpleNamespace(pdf_file='uploads/synthetic.pdf', fields={
        'facility': 'human value', '_parsing': receipt if receipt is not None else {
            'run_id': 'synthetic', 'source_sha256': SHA},
        '_parsing_current': {'fields': {'facility': {'status': 'confirmed'}}},
        'source_context': {'pages': [{'page': 99, 'text': 'untrusted'}]}})


def invoke(doc, archive, *, actual_sha=SHA):
    with patch('app.business_review.adapter.document_path', return_value='synthetic-path'), \
         patch('app.business_review.adapter.document_page_count', return_value=2), \
         patch('app.parsing.cache.file_digest', return_value=actual_sha), \
         patch('app.parsing.config.get_settings', return_value=SimpleNamespace(result_cache_dir='synthetic-cache')), \
         patch('app.business_review.c1_evidence._native_original_pages', return_value=([], [])), \
         patch('app.parsing.cache.ResultCache.load_original_text', return_value=archive) as loader:
        return authorized_source_context(doc), loader.call_count



import unittest


class OriginalSourceTests(unittest.TestCase):

    def test_saved_conflict_is_not_silently_resolved_by_old_cache(self):
        conflicted = original_text_context(SHA, [PAGES[0],
            {'page': 1, 'text': 'other literal', 'method': 'stored_ocr'}], 2)
        doc = document({'run_id': 'synthetic', 'source_sha256': SHA, 'source_context': conflicted})
        context, _ = invoke(doc, {'page_count': 2, 'pages': PAGES})
        assert context['coverage'] == 'partial'
        assert context['conflicting_pages'] == [1]
        assert context['missing_pages'] == [1]
        assert [p['page'] for p in context['pages']] == [2]

    def test_archive_internal_conflict_stays_visible_after_merge(self):
        context, _ = invoke(document(), {'page_count': 2, 'pages': [PAGES[0],
            {'page': 1, 'text': 'different original text', 'method': 'stored_ocr'}, PAGES[1]]})
        assert context['coverage'] == 'partial'
        assert context['conflicting_pages'] == [1]
        assert context['missing_pages'] == [1]

    def test_partial_stored_and_archive_pages_merge_without_losing_either(self):
        doc = document({'run_id': 'synthetic', 'source_sha256': SHA,
            'source_context': original_text_context(SHA, PAGES[:1], 2)})
        context, _ = invoke(doc, {'page_count': 2, 'pages': PAGES[1:]})
        assert context['coverage'] == 'complete'
        assert [p['page'] for p in context['pages']] == [1, 2]

    def test_conflicting_original_page_text_is_explicit_not_last_value_wins(self):
        doc = document({'run_id': 'synthetic', 'source_sha256': SHA,
            'source_context': original_text_context(SHA, PAGES[:1], 2)})
        context, _ = invoke(doc, {'page_count': 2, 'pages': [
            {'page': 1, 'text': 'different original text', 'method': 'stored_ocr'}, PAGES[1]]})
        assert context['coverage'] == 'partial'
        assert context['conflicting_pages'] == [1]
        assert context['missing_pages'] == [1]

    def test_old_task_recovers_full_pages_without_changing_fields(self):
        doc = document(); before = copy.deepcopy(doc.fields)
        context, calls = invoke(doc, {'page_count': 2, 'pages': PAGES})
        assert calls == 1 and context['coverage'] == 'complete'
        assert context['pages'][1]['text'] == PAGES[1]['text']
        assert doc.fields == before
        spans = _source_spans({'source_context': context})
        assert any('source-only clause' in span[0] and span[1] == 2 for span in spans)


    def test_new_import_context_survives_current_field_only_refresh_without_cache(self):
        doc = document({'run_id': 'synthetic', 'source_sha256': SHA,
            'source_context': original_text_context(SHA, PAGES, 2)})
        context, calls = invoke(doc, None)
        assert calls == 0 and context['coverage'] == 'complete'


    def test_wrong_original_does_not_recover_another_sources_cache(self):
        context, calls = invoke(document(), {'page_count': 2, 'pages': PAGES}, actual_sha='b' * 64)
        assert calls == 0 and context['coverage'] == 'unavailable'
        assert context['source_issue'] == 'ORIGINAL_SOURCE_MISMATCH'


    def test_no_receipt_never_trusts_client_context(self):
        context, calls = invoke(document({}), {'page_count': 2, 'pages': PAGES})
        assert calls == 0 and context['pages'] == []


    def test_cache_missing_or_partial_keeps_specific_source_gap(self):
        context, _ = invoke(document(), None)
        assert context['coverage'] == 'unavailable' and context['missing_pages'] == [1, 2]
        partial, _ = invoke(document(), {'page_count': 2, 'pages': PAGES[:1]})
        assert partial['coverage'] == 'partial' and partial['missing_pages'] == [2]


    def test_mismatched_archive_page_count_not_claimed_complete(self):
        context, _ = invoke(document(), {'page_count': 3, 'pages': PAGES})
        assert context['coverage'] == 'unavailable'


def synthetic_pdf(path, texts, image_pages=()):
    """Minimal real PDF fixture: literal text and optional large raster, no OCR."""
    objects = [b'', b'', b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    page_ids = []
    for number, text in enumerate(texts, 1):
        content = b''
        if number in image_pages:
            pixels = zlib.compress(b'\xff' * (20 * 20 * 3))
            objects.append(b'<< /Type /XObject /Subtype /Image /Width 20 /Height 20 '
                b'/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode /Length ' +
                str(len(pixels)).encode() + b' >>\nstream\n' + pixels + b'\nendstream')
            image_id = len(objects)
            content += b'q 580 0 0 740 0 0 cm /Im1 Do Q\n'
        if text:
            literal = text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')
            content += ('BT /F1 10 Tf 20 760 Td (' + literal + ') Tj ET').encode('ascii')
        objects.append(b'<< /Length ' + str(len(content)).encode() + b' >>\nstream\n' + content + b'\nendstream')
        stream_id = len(objects)
        image = f' /XObject << /Im1 {image_id} 0 R >>' if number in image_pages else ''
        objects.append((f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] '
            f'/Resources << /Font << /F1 3 0 R >>{image} >> /Contents {stream_id} 0 R >>').encode())
        page_ids.append(len(objects))
    objects[0] = b'<< /Type /Catalog /Pages 2 0 R >>'
    objects[1] = (f'<< /Type /Pages /Count {len(page_ids)} /Kids [' +
        ' '.join(f'{n} 0 R' for n in page_ids) + '] >>').encode()
    data = b'%PDF-1.4\n'; offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(data)); data += f'{number} 0 obj\n'.encode() + obj + b'\nendobj\n'
    start = len(data)
    data += f'xref\n0 {len(offsets)}\n0000000000 65535 f \n'.encode()
    data += b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets[1:])
    data += f'trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF'.encode()
    path.write_bytes(data)


class NativeOriginalSourceTests(unittest.TestCase):
    TEXT = 'Synthetic original literal source has enough readable words for this complete physical page.'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'native.pdf'

    def read(self, texts, *, receipt=None, images=(), archive=None, configure=None):
        synthetic_pdf(self.path, texts, images)
        sha = hashlib.sha256(self.path.read_bytes()).hexdigest()
        doc = document(receipt if receipt is not None else {})
        doc.pdf_file = 'uploads/native.pdf'
        if configure:
            configure(doc, sha)
        before = copy.deepcopy(doc.fields)
        with patch('app.config.UPLOAD_DIR', self.root), \
             patch('app.parsing.cache.ResultCache.load_original_text', return_value=archive) as loader:
            context = authorized_source_context(doc)
        self.assertEqual(doc.fields, before)
        return context, sha, loader.call_count

    def test_no_receipt_reads_authorized_real_multipage_pdf_not_client_context(self):
        context, sha, calls = self.read([self.TEXT + ' First.', self.TEXT + ' Second.'])
        self.assertEqual(calls, 0)
        self.assertEqual(context['coverage'], 'complete')
        self.assertEqual(context['source_kind'], 'fresh_native_pdf_pages')
        self.assertEqual(context['source_sha256'], sha)
        self.assertEqual([p['page'] for p in context['pages']], [1, 2])
        for page in context['pages']:
            text_sha = hashlib.sha256(page['text'].encode()).hexdigest()
            self.assertEqual(page['text_sha256'], text_sha)
            self.assertEqual(page['block_id'], f'native-page:{sha}:p{page["page"]}:{text_sha}')
            self.assertEqual(page['source_id_kind'], 'server_native_pdf_page')
            self.assertEqual(page['method'], 'pdf_text')
            self.assertNotIn('bbox', page)
        self.assertNotIn('untrusted', str(context))

    def test_large_image_overlay_and_scan_keep_honest_partial_coverage(self):
        context, _, _ = self.read([self.TEXT, self.TEXT, ''], images=(2, 3))
        self.assertEqual(context['coverage'], 'partial')
        self.assertEqual(context['missing_pages'], [3])
        self.assertEqual([p['page'] for p in context['pages']], [1, 2])
        self.assertIn('PDF_LARGE_IMAGE', context['pages'][1]['issues'])
        self.assertTrue(context['native_read_issues'])

    def test_sparse_text_remains_readable_but_not_complete(self):
        context, _, _ = self.read(['Short overlay'])
        self.assertEqual(context['coverage'], 'partial')
        self.assertEqual(context['pages'][0]['text'], 'Short overlay')
        self.assertEqual(context['pages'][0]['issues'], ['PDF_TEXT_SPARSE'])

    def test_stored_page_is_not_extracted_again_and_missing_page_is_native(self):
        def receipt(doc, sha):
            doc.fields['_parsing'] = {'run_id': 'synthetic', 'source_sha256': sha,
                'source_context': original_text_context(sha, [PAGES[0]], 2)}
        from app.business_review.c1_evidence import _native_original_pages
        with patch('app.business_review.c1_evidence._native_original_pages', wraps=_native_original_pages) as reader:
            context, _, _ = self.read([self.TEXT, self.TEXT + ' Second.'], configure=receipt)
        self.assertEqual(reader.call_args.args[1], [2])
        self.assertEqual(context['source_kind'], 'mixed_original_pages')
        self.assertEqual(context['pages'][0]['text'], PAGES[0]['text'])
        self.assertEqual(context['coverage'], 'complete')

    def test_existing_conflict_is_not_healed_by_native_page(self):
        def receipt(doc, sha):
            doc.fields['_parsing'] = {'run_id': 'synthetic', 'source_sha256': sha,
                'source_context': original_text_context(sha, [], 2, unresolved_conflicting_pages=[1])}
        context, _, _ = self.read([self.TEXT, self.TEXT], configure=receipt)
        self.assertEqual(context['conflicting_pages'], [1])
        self.assertEqual(context['missing_pages'], [1])
        self.assertEqual([p['page'] for p in context['pages']], [2])

    def test_wrong_receipt_sha_prevents_native_and_cache_read(self):
        with patch('app.business_review.c1_evidence._native_original_pages') as reader:
            context, _, calls = self.read([self.TEXT], receipt={'run_id': 'synthetic', 'source_sha256': SHA})
        reader.assert_not_called()
        self.assertEqual(calls, 0)
        self.assertEqual(context['source_issue'], 'ORIGINAL_SOURCE_MISMATCH')

    def test_complete_stored_context_never_extracts_native_or_loads_cache(self):
        def receipt(doc, sha):
            doc.fields['_parsing'] = {'run_id': 'synthetic', 'source_sha256': sha,
                'source_context': original_text_context(sha, PAGES, 2)}
        with patch('app.business_review.c1_evidence._native_original_pages') as reader:
            context, _, calls = self.read([self.TEXT, self.TEXT], configure=receipt)
        reader.assert_not_called()
        self.assertEqual(calls, 0)
        self.assertEqual(context['source_kind'], 'stored_original_pages')

    def test_complete_archive_never_extracts_native(self):
        def receipt(doc, sha):
            doc.fields['_parsing'] = {'run_id': 'synthetic', 'source_sha256': sha}
        with patch('app.business_review.c1_evidence._native_original_pages') as reader:
            context, _, calls = self.read([self.TEXT, self.TEXT], configure=receipt,
                archive={'page_count': 2, 'pages': PAGES})
        reader.assert_not_called()
        self.assertEqual(calls, 1)
        self.assertEqual(context['coverage'], 'complete')

    def test_archive_conflict_is_not_healed_by_native_text(self):
        def receipt(doc, sha):
            doc.fields['_parsing'] = {'run_id': 'synthetic', 'source_sha256': sha}
        context, _, _ = self.read([self.TEXT, self.TEXT], configure=receipt,
            archive={'page_count': 2, 'pages': [PAGES[0],
                {'page': 1, 'text': 'Conflicting stored original.', 'method': 'stored_ocr'}]})
        self.assertEqual(context['conflicting_pages'], [1])
        self.assertEqual(context['missing_pages'], [1])
        self.assertEqual([p['page'] for p in context['pages']], [2])

    def test_page_extraction_failure_keeps_other_physical_pages(self):
        import pdfplumber.page
        extract = pdfplumber.page.Page.extract_words
        def partial(page, *args, **kwargs):
            if page.page_number == 2:
                raise ValueError('synthetic page fault')
            return extract(page, *args, **kwargs)
        with patch('pdfplumber.page.Page.extract_words', autospec=True, side_effect=partial):
            context, _, _ = self.read([self.TEXT] * 3)
        self.assertEqual([p['page'] for p in context['pages']], [1, 3])
        self.assertEqual(context['missing_pages'], [2])
        self.assertEqual(context['coverage'], 'partial')
        self.assertEqual(context['native_read_issues'][0]['codes'], ['PDF_TEXT_EXTRACTION_FAILED'])
