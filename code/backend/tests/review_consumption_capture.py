"""Capture a supplied field snapshot at the real C1 seam, without inference.

Input contains task metadata/documents and rule IDs only, never grading answers.
SDK execution is replaced with an explicit failure after its input is captured.
No API, application service, task persistence or business DB is used.
"""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch


def capture_review_input(snapshot, rule_ids, *, rule_snapshot=None):
    from app.rule_engine.runner import run_all
    from app.business_review.c1 import C1Client
    from app.business_review.c1_rule_review import review_rules
    from app.business_review.service import _finding
    if not rule_ids or len(rule_ids) != len(set(rule_ids)):
        raise ValueError('Supply unique existing rule IDs')
    task = SimpleNamespace(**{key: deepcopy(snapshot.get(key)) for key in
        ('id', 'task_code', 'borrower', 'drawdown_currency', 'drawdown_amount')})
    task.documents = []
    for source in snapshot['documents']:
        doc = {key: deepcopy(source.get(key)) for key in
            ('id', 'doc_code', 'type_code', 'pdf_file', 'fields', 'field_sources')}
        doc['field_verifications'] = [SimpleNamespace(**deepcopy(row))
                                     for row in source.get('field_verifications') or []]
        task.documents.append(SimpleNamespace(**doc))
    originals = deepcopy([doc.fields for doc in task.documents])
    selected = [row for row in run_all(task.documents) if row.rule_id in rule_ids]
    if {row.rule_id for row in selected} != set(rule_ids):
        raise ValueError('Rule ID is not registered in this candidate')
    findings = [_finding(row) for row in selected]
    captured = []
    def capture(operation, payload, *, model):
        captured.append({'operation': operation, 'model': model, 'payload': deepcopy(payload)})
        raise RuntimeError('OFFLINE_CAPTURE_ONLY_NO_INFERENCE')
    with patch('app.business_review.c1.run_business_analysis', side_effect=capture):
        review_rules(task, findings, C1Client(), rule_snapshot=rule_snapshot)
    if [doc.fields for doc in task.documents] != originals:
        raise AssertionError('Input changed during capture')
    # Capture failures are execution diagnostics, never candidate business answers.
    return {'kind': 'offline_input_capture_no_inference', 'payloads': captured,
            'deterministic_findings': [_finding(row) for row in selected]}
