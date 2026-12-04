from app.business_review.completion_gate import blocking_reason
from app.business_review.service import _has_page_quote_without_bbox
from app.business_review.parsing_refresh import apply_document
from types import SimpleNamespace
import pytest


def test_saved_page_and_quote_without_bbox_are_not_a_hard_completion_blocker():
    source = {'doc_code': 'FOL-01', 'page': 2, 'quote': 'governed by the laws of Hong Kong'}
    assert _has_page_quote_without_bbox(source, {}, 'FOL-01')
    finding = {'tier': 'parse_quality', 'status': 'needs_review', 'field_verification_only': True}
    assert blocking_reason(finding) is None


def test_missing_source_or_wrong_document_is_not_reclassified_as_bbox_only():
    assert not _has_page_quote_without_bbox(None, {'evidence_refs': []}, 'FOL-01')
    assert not _has_page_quote_without_bbox(
        {'doc_code': 'OTHER', 'page': 2, 'quote': 'text'}, {}, 'FOL-01')
    assert not _has_page_quote_without_bbox(
        {'doc_code': 'FOL-01', 'page': 2, 'bbox': [0.1, 0.1, 0.2, 0.2], 'quote': 'text'}, {}, 'FOL-01')


def test_verified_page_quote_can_supply_page_without_bbox():
    decision = {'evidence_refs': [{'doc_code': 'FOL-01', 'page': 2, 'text': 'quote',
                                   'citation_status': 'verified'}]}
    assert _has_page_quote_without_bbox({'page': 2}, decision, 'FOL-01')


def test_cached_refresh_restores_same_value_candidate_source_without_changing_value():
    pytest.importorskip('PIL')
    candidate = {'normalized_value': 'Hong Kong',
                 'source': {'page': 2, 'bbox': [0.1, 0.2, 0.8, 0.3]}, 'issues': []}
    machine = {'key': 'cgt_field_5', 'data_type': 'text', 'value': 'Hong Kong',
               'effective_value': 'Hong Kong', 'ai_resolution': {'value': 'Hong Kong'},
               'ai_resolution_basis': {'source_sha256': 'a' * 64},
               'candidates': [candidate], 'citation_check_version': 'source-page-v1',
               'source': None, 'evidence_refs': [], 'location_status': 'unavailable', 'scope': {'pages': [2]}}
    doc = SimpleNamespace(doc_code='CGT_GUARANTEE-01', pdf_file='uploads/x.pdf',
        type_code='GUARANTEE', field_sources={}, fields={
            'cgt_field_5': 'Hong Kong',
            '_parsing': {'source_sha256': 'a' * 64, 'fields': {'cgt_field_5': {
                'status': 'accepted', 'final_value': 'Hong Kong', 'machine': machine}}}})
    refreshed = {'doc_code': 'CGT_GUARANTEE-01', 'pdf_file': 'uploads/x.pdf',
        'type_code': 'GUARANTEE', 'source_sha256': 'a' * 64, 'page_count': 3,
        'fields': [machine]}

    changed = apply_document(doc, refreshed, actor_id=10, resolution={}, resolve_with_ai=True)

    assert changed
    assert doc.fields['cgt_field_5'] == 'Hong Kong'
    assert doc.field_sources['cgt_field_5']['page'] == 2
    assert doc.field_sources['cgt_field_5']['bbox'] == candidate['source']['bbox']
