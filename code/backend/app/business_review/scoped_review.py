"""Re-evaluate selected conditions while preserving unrelated saved findings."""
from copy import deepcopy


def changed_rule_ids(previous, snapshot):
    old = ((getattr(previous, 'decision_model', None) or {}).get('rule_settings_snapshot') or {})
    versions = old.get('versions') or {}
    changed = {key for key, row in snapshot['rules'].items()
               if versions.get(key) != {'version': row['version'], 'content_hash': row['content_hash']}}
    # An instance rerun retains its peers' original rule revisions. They still
    # need to be picked up by the existing automatic rule-update command.
    for finding in getattr(previous, 'findings', None) or []:
        revision = finding.get('rule_revision')
        current = snapshot['rules'].get(finding.get('rule_id'))
        if revision and current and any(revision.get(key) != current[key]
                                       for key in ('version', 'content_hash')):
            changed.add(finding['rule_id'])
    return changed


def review_scope(previous, task, snapshot, rule_ids=(), finding_ids=()):
    """A current saved run is needed to keep the rest of a partial result."""
    from .service import input_fingerprint
    if not previous or previous.input_hash != input_fingerprint(task):
        if finding_ids or rule_ids:
            raise ValueError('审核结果已过期或尚未生成，请刷新并更新受影响项后再单项重审；未启动全案审核')
        return None
    instances = set(finding_ids)
    unknown = instances - {row['finding_id'] for row in previous.findings or []}
    if unknown:
        raise LookupError('所选审核项不属于当前审核结果：' + '、'.join(sorted(unknown)))
    # A specific instance request must not turn into every payment using its
    # rule. Automatic rule updates remain available through the original {}.
    selected = set(rule_ids) | (set() if instances else changed_rule_ids(previous, snapshot))
    if not selected and not instances:
        return None
    return {'kind': 'rules', 'rule_ids': sorted(selected), 'source_run_id': previous.id,
            'finding_ids': sorted(instances),
            'parse_document_ids': []}


def select_findings(findings, previous, scope, snapshot, task=None):
    """Use real field dependencies, never the expected verdict, to select work."""
    old = {row['finding_id']: row for row in previous.findings or []}
    instances = set(scope.get('finding_ids') or [])
    if instances:
        if previous.id != scope.get('source_run_id'):
            raise ValueError('审核版本已更新，请刷新后重新选择审核项')
        if instances - set(old) or instances - {row['finding_id'] for row in findings}:
            raise ValueError('所选审核项已变化，请刷新后重新选择；未启动全案审核')
    requested = set(scope.get('rule_ids') or []) | (
        set() if instances else changed_rule_ids(previous, snapshot))
    changed_docs = set(scope.get('changed_document_codes') or [])
    changed_docs.update(scope.get('doc_codes') or [])
    changed_docs.update(item['doc_code'] for item in scope.get('changes') or []
                        if item.get('doc_code'))
    selected, retained = [], []
    by_id = {doc.id: doc.doc_code for doc in getattr(task, 'documents', [])}
    by_type = {}
    for doc in getattr(task, 'documents', []):
        by_type.setdefault(getattr(doc.type_code, 'value', doc.type_code), set()).add(doc.doc_code)

    def cited_codes(value):
        if isinstance(value, list):
            return set().union(*(cited_codes(item) for item in value)) if value else set()
        if not isinstance(value, dict):
            return set()
        codes = {value['doc_code']} if value.get('doc_code') else set()
        if value.get('doc_id') in by_id:
            codes.add(by_id[value['doc_id']])
        for item in value.values():
            if isinstance(item, (dict, list)):
                codes.update(cited_codes(item))
        return codes

    for finding in findings:
        prior = old.get(finding['finding_id'])
        dependency_codes = set((finding.get('reuse_basis') or {}).get('document_codes') or [])
        dependency_codes.update((prior or {}).get('reuse_basis', {}).get('document_codes') or [])
        # Editable field dependencies and actual evidence reads may go beyond
        # the original source workbook's static document-type list.
        revision = snapshot['rules'].get(finding['rule_id']) or {}
        for ref in revision.get('dependencies') or []:
            dependency_codes.update(by_type.get(ref['document_type'], set()))
        dependency_codes.update(cited_codes((prior or {}).get('related_fields') or []))
        dependency_codes.update(cited_codes((prior or {}).get('evidence_refs') or []))
        dependency_codes.update(cited_codes(((prior or {}).get('c1_review') or {}).get('trace') or []))
        if (prior is None or finding['finding_id'] in instances or finding['rule_id'] in requested
                or bool(changed_docs & dependency_codes)
                or scope.get('shared_facility_context_changed')
                or finding.get('transaction_scope') != prior.get('transaction_scope')):
            selected.append(finding)
        else:
            retained.append(deepcopy(prior))
    return selected, retained


def evaluate_selected(task, findings, previous, scope, snapshot, valid_location):
    from .c1_workflow import run_c1
    selected, retained = select_findings(findings, previous, scope, snapshot, task)
    # Batch only the selected questions; the SDK still has every authorized
    # original as evidence. No previous C1 answer is supplied as an expectation.
    outputs = [run_c1(task, selected, valid_location,
                      review_all=True, rule_snapshot=snapshot)] if selected else []
    merged = {row['finding_id']: row for row in selected}
    retained_ids = []
    for row in retained:
        row['reused_from_run_id'] = previous.id
        row['reused_from_input_hash'] = previous.input_hash
        merged[row['finding_id']] = row
        if row.get('c1_review'):
            retained_ids.append(row['finding_id'])
    findings[:] = [merged[row['finding_id']] for row in findings]
    rows = [row['c1_review'] for row in findings if row.get('c1_review')]
    decided = sum(row.get('status') in {'pass', 'fail', 'not_applicable'} for row in rows)
    decision = deepcopy(previous.decision_model or {})
    for key in ('resume_source_run_id', 'resumed_finding_ids', 'resume_scope'):
        decision.pop(key, None)
    decision.update(status='completed' if decided == len(rows) else 'partial',
        executed_nodes=sum(row.get('stage') != 'skipped' for row in rows),
        decided_nodes=decided, unknown_nodes=len(rows) - decided,
        retryable=any(row.get('service_error') for row in rows),
        calls=[call for output in outputs for call in output.get('calls') or []],
        runs=[run for output in outputs for run in output.get('runs') or []],
        reused_rule_ids=retained_ids, reused_run_id=previous.id,
        selected_finding_ids=[row['finding_id'] for row in selected],
        reuse_scope={row['finding_id']: deepcopy(row.get('reuse_basis')) for row in findings},
        partial_review={'source_run_id': previous.id,
                        'requested_rule_ids': list(scope.get('rule_ids') or []),
                        'requested_finding_ids': sorted(set(scope.get('finding_ids') or [])),
                        'pending_rule_ids': sorted({row['rule_id'] for row in retained}
                                                   & changed_rule_ids(previous, snapshot)),
                        'changed_document_codes': list(scope.get('changed_document_codes') or []),
                        'executed_finding_ids': [row['finding_id'] for row in selected],
                        'retained_finding_ids': [row['finding_id'] for row in retained]})
    return decision
