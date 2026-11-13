import copy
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
