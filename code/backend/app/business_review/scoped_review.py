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


def review_scope(previous, task, snapshot, rule_ids=(), finding_ids=(), *,
                 review_mode='auto', supplemental_info=''):
    """An explicit command can review current inputs without auto-running on save."""
    from .service import input_fingerprint
    if not previous:
        if finding_ids or rule_ids:
            raise ValueError('尚无审核结果，请先开始初审')
        return None
    if review_mode == 'all':
        return {'kind': 'full', 'parse_document_ids': [], 'force_review': True, 'source_run_id': previous.id}
    instances = set(finding_ids)
    unknown = instances - {row['finding_id'] for row in previous.findings or []}
    if unknown:
        raise LookupError('所选审核项不属于当前审核结果：' + '、'.join(sorted(unknown)))
    selected = set(rule_ids) | (set() if instances else changed_rule_ids(previous, snapshot))
    changed = previous.input_hash != input_fingerprint(task)
    pending = (getattr(task, 'association_data', None) or {}).get('pending_review_changes') or {}
    model_changed = snapshot.get('review_model') != ((previous.decision_model or {}).get('rule_settings_snapshot') or {}).get('review_model')
    # Unknown legacy changes and association edits can affect grouping globally.
    if not instances and not selected and not changed and review_mode != 'affected' and not (model_changed and snapshot.get('review_model')):
        return None
    scope = {'kind': 'rules', 'rule_ids': sorted(selected), 'source_run_id': previous.id,
             'finding_ids': sorted(instances), 'parse_document_ids': [],
             'supplemental_info': supplemental_info.strip(), 'input_changed': changed}
    if not instances and model_changed and snapshot.get('review_model'):
        scope['shared_facility_context_changed'] = True
    if not instances and changed:
        scope['changed_document_codes'] = pending.get('doc_codes') or []
        scope['shared_facility_context_changed'] = bool(scope.get('shared_facility_context_changed') or pending.get('association_changed') or not pending.get('doc_codes'))
        scope['changed_document_types'] = pending.get('document_types') or []
    return scope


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
        dependency_types = {ref['document_type'] for ref in revision.get('dependencies') or []}
        for ref in revision.get('dependencies') or []:
            dependency_codes.update(by_type.get(ref['document_type'], set()))
        dependency_codes.update(cited_codes((prior or {}).get('related_fields') or []))
        dependency_codes.update(cited_codes((prior or {}).get('evidence_refs') or []))
        dependency_codes.update(cited_codes(((prior or {}).get('c1_review') or {}).get('trace') or []))
        if (prior is None or finding['finding_id'] in instances or finding['rule_id'] in requested
                or bool(changed_docs & dependency_codes)
                or bool(set(scope.get('changed_document_types') or []) & dependency_types)
                or (not instances and (prior or {}).get('pending_review'))
                or (not instances and ((prior or {}).get('c1_review') or {}).get('service_error'))
                or scope.get('shared_facility_context_changed')
                or finding.get('transaction_scope') != prior.get('transaction_scope')):
            selected.append(finding)
        else:
            kept = deepcopy(prior)
            # Persist a truthful current-run marker without replacing the peer's
            # original verdict, revision, citations or disposition.
            revision = prior.get('rule_revision') or {}
            if revision and any(revision.get(key) != (snapshot['rules'].get(finding['rule_id']) or {}).get(key)
                                for key in ('version', 'content_hash')):
                from .rule_settings import annotate_current_rule_configuration
                kept = annotate_current_rule_configuration([kept], snapshot)[0]
            if scope.get('input_changed') and finding.get('reuse_basis') != prior.get('reuse_basis'):
                kept.update(pending_review=True, status='needs_review', requires_resolution=True,
                            reason='材料已修改，本项尚未重新审核；请重审本项或全部重新审核。',
                            why='材料已修改，本项尚未重新审核；请重审本项或全部重新审核。',
                            risk_level=None, resolution=None)
            retained.append(kept)
    return selected, retained


def evaluate_selected(task, findings, previous, scope, snapshot, valid_location):
    from .c1_workflow import run_c1
    selected, retained = select_findings(findings, previous, scope, snapshot, task)
    note = scope.get('supplemental_info', '').strip()
    if note:
        for finding in selected:
            if finding['finding_id'] in scope.get('finding_ids', []):
                finding['supplemental_info'] = note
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
    rows = [{**row['c1_review'], **({'status': 'needs_review'} if row.get('pending_review') else {})}
            for row in findings if row.get('c1_review')]
    decided = sum(row.get('status') in {'pass', 'fail', 'not_applicable'} for row in rows)
    decision = deepcopy(previous.decision_model or {})
    for key in ('resume_source_run_id', 'resumed_finding_ids', 'resume_scope'):
        decision.pop(key, None)
    decision.update(status='completed' if decided == len(rows) else 'partial',
        review_model=(snapshot or {}).get('review_model'),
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
