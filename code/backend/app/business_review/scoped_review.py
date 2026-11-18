"""Re-evaluate selected conditions while preserving unrelated saved findings."""
from copy import deepcopy


def _retire_resolved_field_errors(task, decision, source_run_id):
    """Retire only identified SDK item errors superseded by current field proof."""
    resolution = decision.get('field_resolution') or {}
    if not resolution.get('errors'):
        return
    from .verifications import effective_statuses
    from ..parsing.current import current_parsing
    from ..parsing.pipeline import field_resolution_definitions, has_field_resolution
    retained, resolved = [], []
    for error in resolution['errors']:
        if not isinstance(error, dict):
            retained.append(error)
            continue
        identity = error.get('id', '')
        code, _, key = identity.rpartition(':') if isinstance(identity, str) else ('', '', '')
        matches = [doc for doc in getattr(task, 'documents', [])
                   if ((getattr(doc, 'fields', None) or {}).get('_parsing') or {}).get(
                       'source_doc_code', getattr(doc, 'doc_code', None)) == code]
        if (error.get('code') not in {'SDK_FIELD_RESOLUTION_ITEM_ERROR', 'SDK_FIELD_RESOLUTION_UNAVAILABLE',
                'AI_FIELD_MISSING_OR_DUPLICATE_ID', 'INVALID_AI_FIELD_DTO', 'AI_FIELD_NO_APPLIED_RESULT'}
                or not key or len(matches) != 1):
            retained.append(error)
            continue
        doc = matches[0]
        original = (doc.fields or {}).get('_parsing') or {}
        current = current_parsing(doc.fields)
        same_source = (original.get('source_sha256') and current.get('source_sha256') == original['source_sha256']
            and current.get('run_id') == original.get('run_id')
            and all(not error.get(name) or error[name] == original.get(name)
                    for name in ('run_id', 'source_sha256'))
            and (not error.get('doc_code') or error['doc_code'] == code))
        human = effective_statuses(doc).get(key) if same_source else None
        proof = 'current_human_verification' if human in {'confirmed', 'absent_in_source', 'masked_in_source'} else None
        field = (current.get('fields') or {}).get(key, {}).get('machine') or {}
        latest = current.get('field_resolution') or {}
        if not proof and same_source and identity in (latest.get('applied_ids') or []):
            definition = field_resolution_definitions(getattr(doc.type_code, 'value', doc.type_code)).get(key)
            document = {**current, 'doc_code': code, 'type_code': getattr(doc.type_code, 'value', doc.type_code)}
            if (definition and field.get('ai_resolution_basis') and field.get('key') == key
                    and not any(not isinstance(item, dict) or not item.get('id') or item['id'] == identity
                                for item in latest.get('errors') or [])
                    and has_field_resolution(field, definition, document)):
                proof = 'current_sdk_result'
        if proof:
            resolved.append(dict(source_run_id=source_run_id, error=deepcopy(error),
                doc_id=doc.id, source_sha256=original['source_sha256'], basis=proof,
                **({'verification_status': human} if human else {})))
        else:
            retained.append(error)
    resolution['errors'] = retained
    if resolved:
        resolution['resolved_errors'] = [*(resolution.get('resolved_errors') or []), *resolved]
        if not retained and resolution.get('status') == 'partial_error':
            resolution['status'] = 'completed'


def changed_rule_ids(previous, snapshot):
    old = ((getattr(previous, 'decision_model', None) or {}).get('rule_settings_snapshot') or {})
    versions = old.get('versions') or {}
    changed = {key for key, row in snapshot['rules'].items()
               if versions.get(key) != {'version': row['version'], 'content_hash': row['content_hash']}}
    changed.update(key for key, row in snapshot.get('deleted_rules', {}).items()
        if (old.get('deleted_versions') or {}).get(key) !=
            {'version': row['version'], 'content_hash': row['content_hash']})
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
    explicit = bool(instances or rule_ids)
    selected = set() if instances else (set(rule_ids) if explicit else changed_rule_ids(previous, snapshot))
    changed = previous.input_hash != input_fingerprint(task)
    pending = (getattr(task, 'association_data', None) or {}).get('pending_review_changes') or {}
    model_changed = snapshot.get('review_model') != ((previous.decision_model or {}).get('rule_settings_snapshot') or {}).get('review_model')
    # Unknown legacy changes and association edits can affect grouping globally.
    if not instances and not selected and not changed and review_mode != 'affected' and not (model_changed and snapshot.get('review_model')):
        return None
    scope = {'kind': 'rules', 'rule_ids': sorted(selected), 'source_run_id': previous.id,
             'finding_ids': sorted(instances), 'parse_document_ids': [],
             'supplemental_info': supplemental_info.strip(), 'input_changed': changed,
             'explicit_selection': explicit}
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
    requested = set(scope.get('rule_ids') or [])
    explicit = bool(instances) or scope.get('explicit_selection', bool(requested))
    changed_rules = changed_rule_ids(previous, snapshot)
    if not explicit:
        requested |= changed_rules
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
        affected = (prior is None or finding['rule_id'] in changed_rules
                or bool(changed_docs & dependency_codes)
                or bool(set(scope.get('changed_document_types') or []) & dependency_types)
                or (not instances and (prior or {}).get('pending_review'))
                or (not instances and ((prior or {}).get('c1_review') or {}).get('service_error'))
                or scope.get('shared_facility_context_changed')
                or finding.get('transaction_scope') != (prior or {}).get('transaction_scope'))
        # An explicit command is a selection, not a hint for affected-item review.
        chosen = (finding['finding_id'] in instances if instances else finding['rule_id'] in requested)
        if chosen or (not explicit and affected):
            selected.append(finding)
        else:
            kept = deepcopy(prior if prior is not None else finding)
            if prior is None:
                kept.pop('c1_review', None)
                kept['execution_status'] = 'not_run'
            # Persist a truthful current-run marker without replacing the peer's
            # original verdict, revision, citations or disposition.
            revision = (prior or {}).get('rule_revision') or {}
            if revision and any(revision.get(key) != (snapshot['rules'].get(finding['rule_id']) or {}).get(key)
                                for key in ('version', 'content_hash')):
                from .rule_settings import annotate_current_rule_configuration
                kept = annotate_current_rule_configuration([kept], snapshot)[0]
            if (prior is None or (explicit and affected) or
                    (scope.get('input_changed') and finding.get('reuse_basis') != prior.get('reuse_basis'))):
                if kept.get('resolution'):
                    kept['previous_resolution'] = deepcopy(kept['resolution'])
                    kept['previous_resolution_run_id'] = previous.id
                    kept['resolution_review_required'] = True
                reason = '本项尚未按当前材料与规则审核；请重审本项或受影响项。'
                kept.update(pending_review=True, status='needs_review', requires_resolution=True,
                            reason=reason, why=reason, summary_issue_key='pending_review',
                            summary_issue_reason=reason, reminder=[], suggestion='请重审本项或受影响项。',
                            risk_level=None, risk_reason=None, resolution=None)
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
    old_ids = {row['finding_id'] for row in previous.findings or []}
    retained_ids = []
    for row in retained:
        if row['finding_id'] in old_ids:
            row['reused_from_run_id'] = previous.id
            row['reused_from_input_hash'] = previous.input_hash
        merged[row['finding_id']] = row
        if row.get('c1_review'):
            retained_ids.append(row['finding_id'])
    findings[:] = [merged[row['finding_id']] for row in findings]
    rows = [{**row['c1_review'], **({'status': 'needs_review'} if row.get('pending_review') else {})}
            for row in findings if row.get('c1_review')]
    decided = sum(row.get('status') in {'pass', 'fail', 'not_applicable'} for row in rows)
    unknown = len(rows) - decided + sum(bool(row.get('pending_review'))
                                      for row in findings if not row.get('c1_review'))
    decision = deepcopy(previous.decision_model or {})
    _retire_resolved_field_errors(task, decision, previous.id)
    for key in ('resume_source_run_id', 'resumed_finding_ids', 'resume_scope'):
        decision.pop(key, None)
    decision.update(status='partial' if unknown else 'completed',
        review_model=(snapshot or {}).get('review_model'),
        executed_nodes=sum(row.get('stage') != 'skipped' for row in rows),
        decided_nodes=decided, unknown_nodes=unknown,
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
                        'retained_finding_ids': [row['finding_id'] for row in retained],
                        'pending_finding_ids': [row['finding_id'] for row in retained if row.get('pending_review')]})
    return decision
