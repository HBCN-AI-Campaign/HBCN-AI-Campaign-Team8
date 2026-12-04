"""Offline subject grouping: no OCR, model service or database is contacted."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import unittest
from fastapi import HTTPException

from app.business_review import orchestration
from app.business_review.service import input_fingerprint
from app.business_review.subject_groups import resolve_subjects, save_subjects, subject_payload, subject_view
from app.assistant_business import _normalize


def make_task():
    specs = [
        {'key': 'guarantor', 'label': '保证人名称', 'source_definition': {'valueKind': 'party_name', 'semanticDefinition': '本件担保人；名称可含中英文别名'}},
        {'key': 'reg', 'label': '公司注册号', 'source_definition': {'valueKind': 'identifier'}},
        {'key': 'amount', 'label': '金额', 'source_definition': {'valueKind': 'amount'}},
    ]
    documents = [SimpleNamespace(id=i, doc_code=f'DOC-{i}', type_code='CGT_GUARANTEE',
        fields={'guarantor': '测试公司 / Synthetic Limited', 'reg': 'TEST-123', 'amount': '999',
                '_parsing': {'reason': '不得进入主体事实', 'invented_name': '旧推理人物'}},
        field_sources={'guarantor': {'page': 1, 'text': '测试公司 / Synthetic Limited'}},
        field_verifications=[], pdf_file=None) for i in (1, 2, 3)]
    return SimpleNamespace(id=1, task_code='SYNTHETIC', borrower='borrower', drawdown_currency='',
        drawdown_amount=None, documents=documents, status='reviewing', association_data={'_review_config': {
            'rule_set_id': 'guarantee_corporate', 'definition': {'document_types': [
                {'code': 'CGT_GUARANTEE', 'label': '公司保证', 'fields': specs}]}}})


def answer(name='测试公司', aliases=None):
    return {'items': [{'id': 'guarantee_subjects', 'value': {'subjects': [{
        'name': name, 'aliases': aliases or ['Synthetic Limited'], 'role': 'corporate_guarantee',
        'identity_refs': [{'doc_id': 1, 'field_key': 'reg'}], 'document_ids': [1, 2]}],
        'shared_document_ids': [3]}, 'reason': '同一注册号支持中英文别名'}], 'model_trace': []}


def test_one_call_groups_aliases_all_documents_and_cache_without_old_reasoning():
    task = make_task()
    before = input_fingerprint(task)
    with patch('app.assistant_business.run_business_analysis', return_value=answer()) as model:
        result = resolve_subjects(task)
        assert len(result['subjects']) == 1
        assert result['subjects'][0]['document_ids'] == [1, 2]
        assert result['shared_document_ids'] == [3]
        assert result['confirmed'] is False
        assert result['source'] == 'ai'
        assert result['subjects'][0]['identity_refs'] == [{'doc_id': 1, 'field_key': 'reg'}]
        payload = model.call_args.args[1]
        assert {doc['doc_id'] for doc in payload['documents']} == {1, 2, 3}
        assert all(set(doc['fields']) == {'guarantor', 'reg'} for doc in payload['documents'])
        assert '不得进入主体事实' not in str(payload)
        assert '本件担保人' in str(payload)
        assert resolve_subjects(task)['subjects'] == result['subjects']
        assert model.call_count == 1
    assert input_fingerprint(task) == before
    task.documents[0].fields['amount'] = '1000'
    assert input_fingerprint(task) != before
    assert subject_view(task)['subjects'][0]['id'] == result['subjects'][0]['id']


def test_stable_identifier_across_display_language_change_and_manual_priority():
    task = make_task()
    with patch('app.assistant_business.run_business_analysis', return_value=answer()):
        first = resolve_subjects(task)
    task.documents[0].fields['guarantor'] = 'Synthetic Limited'
    with patch('app.assistant_business.run_business_analysis', return_value=answer('Synthetic Limited', ['测试公司'])):
        second = resolve_subjects(task)
    assert first['subjects'][0]['id'] == second['subjects'][0]['id']
    before = input_fingerprint(task)
    save_subjects(task, {'subjects': [{'id': 'manual', 'name': '人工主体', 'role': 'corporate_guarantee',
        'document_ids': [2]}], 'shared_document_ids': []}, 7)
    assert input_fingerprint(task) != before
    with patch('app.assistant_business.run_business_analysis') as model:
        assert resolve_subjects(task)['subjects'][0]['id'] == 'manual'
        model.assert_not_called()


def test_failed_or_foreign_model_output_falls_back_with_warning_without_blocking():
    task = make_task()
    task.documents[0].fields['cgt_field_9'] = '可用主体'
    response = answer()
    response['items'][0]['value']['subjects'][0]['document_ids'] = [999]
    with patch('app.assistant_business.run_business_analysis', return_value=response):
        result = resolve_subjects(task)
    assert result['execution_status'] == 'failed'
    assert result['reminder']
    assert result['subjects'][0]['name'] == '可用主体'
    assert result['confirmed'] is False
    with patch('app.assistant_business.run_business_analysis', return_value=answer()) as retry:
        assert resolve_subjects(task)['execution_status'] == 'completed'
        retry.assert_called_once()


def test_distinct_people_keep_separate_identity_materials_and_can_share_legal_opinion():
    task = make_task()
    task.documents[0].fields['reg'] = 'PERSON-A'
    task.documents[1].fields['reg'] = 'PERSON-B'
    result = answer()
    result['items'][0]['value']['subjects'] = [
        {'name': name, 'role': 'personal_guarantee', 'aliases': [], 'document_ids': [doc_id],
         'identity_refs': [{'doc_id': doc_id, 'field_key': 'reg'}]}
        for name, doc_id in [('甲', 1), ('乙', 2)]]
    with patch('app.assistant_business.run_business_analysis', return_value=result):
        value = resolve_subjects(task)
    assert len(value['subjects']) == 2
    assert len({row['id'] for row in value['subjects']}) == 2
    assert [row['document_ids'] for row in value['subjects']] == [[1], [2]]
    assert value['shared_document_ids'] == [3]


def test_snapshot_uses_same_new_subjects_before_rules_and_review():
    task = make_task()
    old = {'subjects': {'subjects': []}, 'rules': {}}
    observed = []
    def rules(documents, *, rule_snapshot):
        observed.append(rule_snapshot)
        return []
    def review(task, results, **kwargs):
        observed.append(kwargs['rule_snapshot'])
        return [], {}
    with patch('app.assistant_business.run_business_analysis', return_value=answer()), \
         patch.object(orchestration, 'run_all', side_effect=rules), \
         patch.object(orchestration, 'evaluate_review', side_effect=review), \
         patch('app.business_review.service.persist_working_values'):
        orchestration.evaluate_snapshot(task, None, 7, rule_snapshot=old, field_resolution={})
    assert observed[0] is observed[1]
    assert len(observed[0]['subjects']['subjects']) == 1
    assert old['subjects']['subjects'] == []


def test_locked_persist_only_suggestions_after_fingerprint_check():
    task = make_task()
    before = input_fingerprint(task)
    snapshot = deepcopy(task)
    with patch('app.assistant_business.run_business_analysis', return_value=answer()):
        resolve_subjects(snapshot)
    task.association_data['unrelated'] = 'keep'
    db = MagicMock()
    with patch.object(orchestration, 'lock_task_inputs', return_value=task), \
         patch.object(orchestration, 'latest_review_run', return_value=None):
        orchestration.lock_review_snapshot(db, snapshot, before, None)
    assert task.association_data['unrelated'] == 'keep'
    assert '_subjects' not in task.association_data
    assert subject_view(task)['source'] == 'ai'
    assert input_fingerprint(task) == before
    save_subjects(task, {'subjects': [], 'shared_document_ids': []}, 7)
    with patch.object(orchestration, 'lock_task_inputs', return_value=task), \
         patch.object(orchestration, 'latest_review_run', return_value=None):
        try:
            orchestration.lock_review_snapshot(db, snapshot, before, None)
            raise AssertionError('Changed human subjects must invalidate the snapshot')
        except HTTPException as error:
            assert error.status_code == 409
    assert subject_view(task)['subjects'] == []


def test_subject_document_labels_prefer_current_then_original_filename():
    task = make_task()
    task.documents[0].fields['_parsing_current'] = {'source_filename': '当前原件.pdf'}
    task.documents[0].fields['_parsing']['source_filename'] = '旧文件名.pdf'
    task.documents[1].fields['_parsing']['source_filename'] = '原件.pdf'
    view = subject_view(task)
    assert [row['label'] for row in view['available_documents']] == ['当前原件.pdf', '原件.pdf', 'DOC-3']


def test_subject_aggregate_survives_real_normalization_and_failure_keeps_diagnostics():
    task = make_task()
    def normalized(operation, payload):
        response = answer()
        response['items'][0].update(verification_status='needs_review', evidence_refs=[
            {'doc_code': 'DOC-1', 'text': '测试公司'}, {'doc_code': 'DOC-2', 'text': 'TEST-123'}])
        return _normalize(operation, payload, response, [{'runtime_event': 'finished'}])
    with patch('app.assistant_business.run_business_analysis', side_effect=normalized):
        result = resolve_subjects(task)
    assert result['execution_status'] == 'completed'
    assert result['version'] == 'guarantee-subjects/3'
    assert len(result['subjects']) == 1
    assert [ref['doc_code'] for ref in result['model_trace'] if 'doc_code' in ref] == []
    assert subject_payload(task)['items'][0]['allowed_document_codes'] == ['DOC-1', 'DOC-2', 'DOC-3']
    task.documents[0].fields['guarantor'] = '修改后重新组织'
    def rejected(operation, payload):
        response = answer()
        response['items'][0].update(verification_status='needs_review', evidence_refs=[{'doc_code': 'FOREIGN'}])
        return _normalize(operation, payload, response, [{'runtime_event': 'finished'}])
    with patch('app.assistant_business.run_business_analysis', side_effect=rejected):
        failed = resolve_subjects(task)
    assert failed['execution_status'] == 'failed'
    assert failed['error_code'] == 'invalid_items:guarantee_subjects'
    assert failed['model_trace'][-1]['type'] == 'wrong_document_reference'


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(unittest.FunctionTestCase(value) for name, value in globals().items()
                              if name.startswith('test_') and callable(value))
