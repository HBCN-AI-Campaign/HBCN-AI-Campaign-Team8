import copy
import hashlib
from types import SimpleNamespace
from unittest.mock import patch

from app.parsing.original_text_context import original_text_context



import unittest


class OriginalSourceTests(unittest.TestCase):

    def test_invalid_model_row_does_not_remove_same_pages_valid_original(self):
        context = original_text_context('a' * 64, [
            {'page': 1, 'text': 'literal original', 'method': 'stored_ocr'},
            {'page': 1, 'text': 'model reading', 'method': 'stored_ocr', 'text_origin': 'model_transcription'}], 1)
        assert context['coverage'] == 'complete'
        assert context['pages'][0]['text'] == 'literal original'
        assert context['conflicting_pages'] == []

    def test_literal_pages_keep_full_text_and_server_page_identity(self):
        pages = [{'page': 1, 'text': 'clause ' * 10000, 'method': 'stored_ocr'},
                 {'page': 2, 'text': 'continuation', 'method': 'native_text'}]
        before = copy.deepcopy(pages)
        context = original_text_context('a' * 64, pages, 2)
        assert context['coverage'] == 'complete' and context['missing_pages'] == []
        assert context['pages'][0]['text'] == pages[0]['text']
        assert context['pages'][0]['source_id_kind'] == 'server_stored_page_receipt'
        assert context['pages'][0]['block_id'].startswith('stored-page:' + 'a' * 64 + ':p1:')
        assert 'bbox' not in context['pages'][0]
        assert pages == before


    def test_model_text_unknown_methods_and_out_of_range_are_not_original_pages(self):
        context = original_text_context('a' * 64, [
            {'page': 1, 'text': 'model', 'method': 'stored_ocr', 'text_origin': 'model_transcription'},
            {'page': 2, 'text': 'unknown', 'method': 'llm'},
            {'page': 4, 'text': 'outside', 'method': 'stored_ocr'}], 3)
        assert context['coverage'] == 'unavailable'
        assert context['missing_pages'] == [1, 2, 3]
        assert context['pages'] == []


    def test_missing_problematic_and_duplicate_pages_keep_honest_coverage(self):
        context = original_text_context('a' * 64, [
            {'page': 1, 'text': 'first', 'method': 'stored_ocr', 'issues': ['partial']},
            {'page': 2, 'text': 'one', 'method': 'stored_ocr'},
            {'page': 2, 'text': 'different', 'method': 'stored_ocr'}], 3)
        assert context['coverage'] == 'partial'
        assert context['missing_pages'] == [2, 3]
        assert context['pages'][0]['issues'] == ['partial']


    def test_verified_document_retains_server_pages_not_client_context(self):
        import tempfile
        from pathlib import Path
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        tmp_path = Path(directory.name)
        from app.parsing.jobs import verified_document
        upload = tmp_path / 'uploads'; upload.mkdir()
        path = upload / 'source.pdf'; path.write_bytes(b'original file identity fixture')
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        pages = [{'page': 1, 'text': 'unrelated clause not represented by fields', 'method': 'stored_ocr'}]
        original = {'doc_code': 'SYN-DOC', 'type_code': 'FACILITY_LETTER', 'pdf_file': 'uploads/source.pdf',
                    'source_sha256': digest, 'schema_version': 'fixture', 'page_count': 1,
                    'ocr_text_pages': pages, 'issues': [], 'fields': [
                        {'key': 'facility', 'label': 'facility', 'data_type': 'text', 'value': 'kept',
                         'status': 'accepted', 'required': False, 'source': None}]}
        run = {'id': 'SYN-RUN', 'state': 'completed', 'result': {'documents': [original]}}
        doc = SimpleNamespace(parse_run_id='SYN-RUN', doc_code='SYN-DOC', type_code='FACILITY_LETTER',
            pdf_file='uploads/source.pdf', fields={'facility': 'kept', 'source_context': {'text': 'client injection'}},
            field_sources={}, field_confirmations={}, field_evidence={})
        with patch('app.config.UPLOAD_DIR', upload):
            fields, _ = verified_document(doc, 1, receipt_cache={(1, 'SYN-RUN'): run})
        assert fields['facility'] == 'kept'
        assert fields['_parsing']['source_context']['coverage'] == 'complete'
        assert fields['_parsing']['source_context']['pages'][0]['text'] == pages[0]['text']
        assert 'client injection' not in str(fields)
