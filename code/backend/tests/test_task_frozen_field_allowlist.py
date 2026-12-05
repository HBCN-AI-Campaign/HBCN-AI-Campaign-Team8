from types import SimpleNamespace

from app.business_review.parsing_refresh import field_resolution_definitions_for_task


def test_cached_refresh_field_allowlist_uses_the_tasks_frozen_document_definition():
    task = SimpleNamespace(association_data={'_review_config': {
        'rule_set_id': 'guarantee_corporate',
        'definition': {'document_types': [{
            'code': 'CGT_GUARANTEE', 'label': '公司保证书', 'fields': [
                {'key': 'cgt_field_5', 'label': '法律管辖地', 'data_type': 'text'},
            ]}],
            'subject_roles': ['corporate_guarantee']},
    }})
    document = SimpleNamespace(type_code='CGT_GUARANTEE', fields={'_parsing': {}})
    definitions = field_resolution_definitions_for_task(task, document)
    assert 'cgt_field_5' in definitions
    assert 'arbitrary_untrusted_key' not in definitions


def test_cached_refresh_can_use_the_document_receipt_definition_for_legacy_tasks():
    task = SimpleNamespace(association_data={})
    document = SimpleNamespace(type_code='CGT_GUARANTEE', fields={'_parsing': {
        'review_definition': {'document_types': [{
            'code': 'CGT_GUARANTEE', 'label': '公司保证书', 'fields': [
                {'key': 'receipt_field', 'label': '回执字段', 'data_type': 'text'},
            ]}],
            'subject_roles': ['corporate_guarantee']},
    }})
    assert 'receipt_field' in field_resolution_definitions_for_task(task, document)
