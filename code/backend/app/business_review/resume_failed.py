"""Continue missing AI results on one unchanged, already reviewed snapshot."""
from copy import deepcopy


def resume_scope(previous, task):
    from .service import input_fingerprint
    if not previous or previous.input_hash != input_fingerprint(task):
        return None
    if not any((f.get('c1_review') or {}).get('service_error') for f in previous.findings or []):
        return None
    receipt = (previous.decision_model or {}).get('rule_settings_snapshot') or {}
    if receipt.get('status') != 'recorded':
        return None
    scope={'kind': 'resume_failed', 'source_run_id': previous.id,
            'rule_snapshot_hash': receipt['snapshot_hash'], 'parse_document_ids': []}
    for key in ('rule_set_id','definition_hash'):
        if key in receipt:scope[key]=receipt[key]
    return scope


def evaluate_failed(task, previous, scope, rule_snapshot):
    from .c1_workflow import run_c1
    from .service import input_fingerprint, _has_complete_source_location

    receipt = ((previous.decision_model or {}).get('rule_settings_snapshot') or {}) if previous else {}
    if (not previous or previous.id != scope.get('source_run_id')
            or previous.input_hash != input_fingerprint(task)
            or not rule_snapshot or rule_snapshot['snapshot_hash'] != scope.get('rule_snapshot_hash')
            or receipt.get('snapshot_hash') != rule_snapshot['snapshot_hash']):
        raise ValueError('材料或规则已更新，不能沿用该次审核补跑。')
    for key in ('rule_set_id','definition_hash'):
        if ((key in receipt and receipt[key]!=rule_snapshot.get(key))
                or (key in scope and scope[key]!=rule_snapshot.get(key))):
            raise ValueError('材料或规则已更新，不能沿用该次审核补跑。')
    findings = deepcopy(previous.findings)
    pending, retained, selected = [], [], []
    for finding in findings:
        if (finding.get('c1_review') or {}).get('service_error'):
            pending.append(finding['finding_id'])
            finding.update(deepcopy(finding.get('rule_result_before_c1') or {}))
            # This item is being evaluated again. Its former disposition stays
            # in the saved run; persistence carries it forward as history.
            for key in ('resolution', 'reused_from_run_id', 'reused_from_input_hash',
                        'reused_from_task_version'):
                finding.pop(key, None)
            selected.append(finding)
        else:
            finding['reused_from_run_id'] = previous.id
            finding['reused_from_input_hash'] = previous.input_hash
            if finding.get('c1_review'):
                retained.append(finding['finding_id'])
    if not pending:
        raise ValueError('本次审核没有需要补跑的AI执行失败项。')
    outputs = [run_c1(task, selected, _has_complete_source_location,
                      review_all=True, rule_snapshot=rule_snapshot)]
    decision = deepcopy(previous.decision_model)
    from .scoped_review import _retire_resolved_field_errors
    _retire_resolved_field_errors(task, decision, previous.id)
    rows = [f['c1_review'] for f in findings if f.get('c1_review')]
    decided = sum(row.get('status') in {'pass', 'fail', 'not_applicable'} for row in rows)
    decision.update(status='completed' if decided == len(rows) else 'partial',
        executed_nodes=sum(row.get('stage') != 'skipped' for row in rows),
        decided_nodes=decided, unknown_nodes=len(rows) - decided,
        retryable=any(row.get('service_error') for row in rows),
        calls=[call for output in outputs for call in output.get('calls') or []],
        runs=[run for output in outputs for run in output.get('runs') or []],
        reused_rule_ids=retained, reused_run_id=previous.id,
        resume_source_run_id=previous.id, resumed_finding_ids=pending,
        resume_scope='unchanged_inputs_failed_items')
    return findings, decision
