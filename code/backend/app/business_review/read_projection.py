"""Read DTOs only: keep current evidence, load full stored audits on demand."""
from copy import deepcopy
from types import SimpleNamespace

from sqlalchemy import select, text

from .. import models


_INTERNAL_FIELDS = {'_rule_fields', '_auto_adoptions'}
_PARSING_DETAILS = {'facility_context', 'page_diagnostics', 'field_diagnostics'}


def display_fields(fields):
    """Preserve business values and current field evidence without duplicate snapshots.

    Original field status/value/revision remain for version-bound human assertions.
    No value, candidate, quote or current evidence is truncated or deduplicated.
    """
    fields = fields or {}
    result = {key: value for key, value in fields.items() if key not in _INTERNAL_FIELDS}
    current = isinstance(fields.get('_parsing_current'), dict)
    for name in ('_parsing', '_parsing_current'):
        if not isinstance(fields.get(name), dict):
            continue
        parsing = {key: value for key, value in fields[name].items() if key not in _PARSING_DETAILS}
        if name == '_parsing' and current:
            parsing['fields'] = {key: {**{k: v for k, v in audit.items() if k != 'machine'},
                'machine': {k: v for k, v in (audit.get('machine') or {}).items() if k == 'revision'}}
                for key, audit in (parsing.get('fields') or {}).items()}
        result[name] = parsing
    return result


# Project inside PostgreSQL: returning the full JSON to Python already costs the
# measured transfer time. This SELECT never replaces ORM Document.fields.
_DISPLAY_FIELDS_SQL = """
SELECT d.id, d.doc_code, d.type_code, d.pdf_file, d.field_sources,
       (SELECT jsonb_object_agg(f.key,
         CASE WHEN f.key IN ('_parsing', '_parsing_current') AND jsonb_typeof(f.value) = 'object'
           THEN (f.value - ARRAY['facility_context', 'page_diagnostics', 'field_diagnostics'])
             || CASE WHEN f.key = '_parsing' AND jsonb_typeof(d.fields::jsonb -> '_parsing_current') = 'object'
                THEN jsonb_build_object('fields', COALESCE(
                  (SELECT jsonb_object_agg(a.key, (a.value - 'machine') || jsonb_build_object('machine',
                    CASE WHEN a.value -> 'machine' ? 'revision'
                      THEN jsonb_build_object('revision', a.value -> 'machine' -> 'revision')
                      ELSE '{}'::jsonb END))
                   FROM jsonb_each(CASE WHEN jsonb_typeof(f.value -> 'fields') = 'object'
                        THEN f.value -> 'fields' ELSE '{}'::jsonb END) a), '{}'::jsonb))
                ELSE '{}'::jsonb END
           ELSE f.value END)
        FROM jsonb_each(COALESCE(d.fields::jsonb, '{}'::jsonb)) f
        WHERE f.key NOT IN ('_rule_fields', '_auto_adoptions')) AS fields
FROM documents d WHERE d.task_id = :task_id ORDER BY d.id
"""


def documents_for_display(db, task_id, *, include_audit=False):
    """Detached read objects; a compact read must never alter identity-map inputs."""
    if db.bind.dialect.name == 'postgresql' and not include_audit:
        rows = db.execute(text(_DISPLAY_FIELDS_SQL), {'task_id': task_id}).mappings().all()
    else:
        rows = db.execute(select(models.Document.id, models.Document.doc_code,
            models.Document.type_code, models.Document.pdf_file, models.Document.field_sources,
            models.Document.fields).where(models.Document.task_id == task_id)
            .order_by(models.Document.id)).mappings().all()
    records = db.scalars(select(models.FieldVerification).where(models.FieldVerification.task_id == task_id)).all()
    by_document = {}
    for record in records:
        by_document.setdefault(record.doc_id, []).append(record)
    return [SimpleNamespace(**{**row, 'fields': row['fields'] if include_audit else display_fields(row['fields'])},
                            field_verifications=by_document.get(row['id'], [])) for row in rows]


def _trace_issue_summaries(trace):
    if not isinstance(trace, list):
        return []
    summaries = []
    for entry in trace:
        if not isinstance(entry, dict) or not isinstance(entry.get('analysis_issue'), str):
            continue
        summary = {'analysis_issue': entry['analysis_issue']}
        original = entry.get('original_result')
        if isinstance(original, dict):
            summary['original_result'] = {key: original[key] for key in ('id', 'status', 'reason', 'reminder', 'risk_level', 'risk_reason') if key in original}
            if original.get('subrule_results') == []:
                summary['original_result']['subrule_results'] = []
        summaries.append(summary)
    return summaries


def _legacy_reference_status(refs):
    """Label pre-provenance citations without rewriting persisted audit rows."""
    if not isinstance(refs, list):
        return []
    result = []
    for ref in refs:
        if isinstance(ref, dict):
            item = dict(ref)
            if item.get('verification_status') not in {'verified', 'unverified', 'unknown'}:
                item['verification_status'] = 'unknown'
                item['source_kind'] = 'unknown'
                item['verification_note'] = (
                    '来源状态未知：历史记录没有原件引文核验信息；保留原文供初审参考，不据此定位')
            if item.get('verification_status') in {'unverified', 'unknown'}:
                item.pop('page', None)
                item.pop('bbox', None)
                if isinstance(item.get('source'), dict):
                    item['source'] = {key: value for key, value in item['source'].items()
                                      if key not in {'page', 'bbox'}}
            result.append(item)
        else:
            result.append({'text': str(ref), 'verification_status': 'unknown',
                'source_kind': 'unknown', 'verification_note':
                    '来源状态未知：历史记录没有原件引文核验信息；保留原文供初审参考，不据此定位'})
    return result


def _annotate_review_references(finding):
    finding['evidence_refs'] = _legacy_reference_status(finding.get('evidence_refs'))
    review = finding.get('c1_review')
    if isinstance(review, dict):
        review['evidence_refs'] = _legacy_reference_status(review.get('evidence_refs'))
        for subrule in review.get('subrule_results') or []:
            if isinstance(subrule, dict):
                subrule['evidence_refs'] = _legacy_reference_status(subrule.get('evidence_refs'))
    _attach_retrieval_sources(finding, review if isinstance(review, dict) else {})
    return finding


def _attach_retrieval_sources(finding, review):
    """Expose saved runtime receipts before compacting traces; never run retrieval."""
    from ..assistant_business import _external_sources
    from .c1 import _external_ref_supported

    sources = {}
    for entry in review.get('trace') or []:
        if isinstance(entry, dict) and entry.get('runtime_event') == 'external_source_receipts':
            payload = {key: entry.get(key) for key in ('task_id', 'task_version')}
            sources.update(_external_sources(payload, [entry], entry.get('request_id')))
    groups = [finding.get('evidence_refs'), review.get('evidence_refs')]
    groups.extend(row.get('evidence_refs') for row in review.get('subrule_results') or [] if isinstance(row, dict))
    for refs in groups:
        for ref in refs or []:
            if not isinstance(ref, dict):
                continue
            # This display field can only come from a matching runtime receipt.
            ref.pop('retrieval_source', None)
            if (ref.get('verification_status') == 'verified'
                    and ref.get('source_kind') == 'external_excerpt'
                    and _external_ref_supported(ref, sources)):
                source = sources[ref['external_source_ref']]
                ref['retrieval_source'] = {key: source[key] for key in (
                    'tool_name', 'scope', 'document_id', 'document', 'page', 'chunk_id',
                    'source_url', 'reader_url', 'source_type') if key in source}


def display_reference_provenance(finding):
    """Return an isolated finding DTO with conservative legacy citation labels."""
    return _annotate_review_references(deepcopy(finding))


def _separate_analysis_diagnostics(item, issues):
    """Undo only the exact historical C1 append, with its stored original proof.

    This detached display object preserves the model's exact verdict when an
    old citation-only check replaced it. Persisted results and the full audit
    stay intact; structural gaps and model-written doubts are not cleared.
    """
    from .c1 import ANALYSIS_ISSUE_MESSAGES
    review = item['c1_review']
    diagnostics = list(review.get('analysis_diagnostics') or [])
    def format_only(entry):
        # The saved execution snapshot proves this numbered rule is already
        # one independent subrule. Never restore an actually incomplete group.
        original = entry.get('original_result') or {}
        revision = item.get('rule_revision') or {}
        mapping = revision.get('source_mapping') or {}
        subrules = (mapping.get('source_definition') or {}).get('sub_rules')
        return (entry.get('analysis_issue') == 'incomplete_group_result'
            and original.get('id') == item.get('rule_id') == revision.get('rule_id')
            and mapping.get('mapping_kind') == 'numbered_workbook_detail'
            and type(revision.get('sub_no')) is int and isinstance(subrules, list)
            and len(subrules) == 1 and isinstance(subrules[0], dict)
            and subrules[0].get('seq') == revision['sub_no']
            and original.get('subrule_results') == [])
    for entry in issues:
        code = entry['analysis_issue']
        message = ANALYSIS_ISSUE_MESSAGES.get(code)
        if not message:
            continue
        diagnostic = {'code': code, 'message': message}
        if diagnostic not in diagnostics:
            diagnostics.append(diagnostic)
        original = entry.get('original_result') or {}
        reason = original.get('reason')
        if not isinstance(reason, str):
            continue
        appended = reason + '；待核实：' + message
        # Never remove similar words written by the model or a reviewer.
        if review.get('reason') not in (appended, reason):
            continue
        review['reason'] = reason
        for key in ('why', 'reason'):
            if item.get(key) == appended:
                item[key] = reason
        if 'reminder' in original:
            reminder = original['reminder'] or []
            if isinstance(reminder, str):
                reminder = [reminder]
            if isinstance(reminder, list):
                old_reminder = [*reminder, message]
                if review.get('reminder') == old_reminder:
                    review['reminder'] = list(reminder)
                if item.get('reminder') == old_reminder:
                    item['reminder'] = list(reminder)
        if ((code in {'unsupported_evidence', 'unsupported_subrule_evidence'} or format_only(entry))
                and all(entry.get('analysis_issue') in {'unsupported_evidence', 'unsupported_subrule_evidence'} or format_only(entry) for entry in issues)
                and original.get('status') in {'pass', 'fail', 'not_applicable'}
                and item.get('status') == 'needs_review' and review.get('status') == 'needs_review'
                and item.get('reason', item.get('why')) == reason
                and not item.get('resolution') and not review.get('service_error')):
            item['stored_status'] = item['status']
            review['stored_status'] = review['status']
            item['status'] = review['status'] = original['status']
            review['value'] = {'pass': True, 'fail': False}.get(original['status'])
            for key in ('risk_level', 'risk_reason'):
                if original.get(key) is not None:
                    item[key] = review[key] = original[key]
            item['status_basis'] = 'stored_model_result_before_technical_diagnostic'
    if diagnostics:
        review['analysis_diagnostics'] = diagnostics


def display_current_suggestion(finding):
    """Use an explicit completed C1 reminder, retaining the code suggestion as audit.

    An empty reminder is an answer, not permission to resurrect an old handoff.
    Failed, stale or incomplete reviews and independent hard differences retain
    their existing suggestions. This detached projection never edits stored rows.
    """
    item = dict(finding)
    review = item.get('c1_review')
    if (not isinstance(review, dict) or review.get('stage') != 'sdk'
            or review.get('service_error') or review.get('route') == 'stale_input'
            or item.get('route') == 'stale_input' or item.get('pending_review')
            or item.get('hard_rule_difference') or item.get('automation_blocked')
            or item.get('resolution_review_required')
            or review.get('status') not in {'pass', 'fail', 'needs_review', 'not_applicable'}
            or item.get('status') != review.get('status')
            or not isinstance(review.get('reason'), str) or not review['reason'].strip()
            or not isinstance(review.get('reminder'), list)
            or any(not isinstance(value, str) for value in review['reminder'])):
        return item
    if 'suggestion' in item:
        item.setdefault('rule_suggestion_before_c1', item['suggestion'])
    item['reminder'] = list(review['reminder'])
    item['suggestion'] = '；'.join(review['reminder'])
    return item


def display_review(findings, decision_model):
    """Drop execution copies, not conclusions, rule originals or source evidence."""
    displayed = []
    for finding in findings or []:
        item = deepcopy({key: value for key, value in finding.items()
                         if key not in {'c1', 'model_trace', 'reuse_basis'}})
        _annotate_review_references(item)
        if isinstance(item.get('c1_review'), dict):
            review = item['c1_review']
            item['c1_review'] = {key: value for key, value in review.items()
                                 if key not in {'trace', 'model_trace'}}
            issues = _trace_issue_summaries(review.get('trace'))
            if issues:
                item['c1_review']['trace'] = issues
                _separate_analysis_diagnostics(item, issues)
        # Legacy technical downgrades also left requires_resolution=True.
        # Keep real hard-rule differences/evidence blockers independent from
        # the model verdict; normal passed/NA items need no disposition.
        if item.get('status') in {'pass', 'not_applicable'}:
            from .completion_gate import blocking_reason, resolution_blocking_reason
            blocker = blocking_reason(item)
            if not blocker and item.get('requires_resolution') and not item.get('resolution_review_required'):
                item['stored_requires_resolution'] = True
                item['requires_resolution'] = False
            if 'completion_blocked_reason' in item:
                item['completion_blocked_reason'] = blocker
            if 'resolution_blocked_reason' in item:
                item['resolution_blocked_reason'] = resolution_blocking_reason(item)
        displayed.append(display_current_suggestion(item))
    model = {key: value for key, value in (decision_model or {}).items()
             if key not in {'runs', 'calls', 'reuse_scope'}}
    if isinstance(model.get('field_resolution'), dict):
        model['field_resolution'] = {key: value for key, value in model['field_resolution'].items()
                                     if key != 'model_trace'}
    return displayed, model


def compact_run_response(run, task, *, current_input_digest=None):
    """Use the same read projection for write receipts, retaining full DB audits."""
    from .service import run_response
    response = run_response(run, task, current_input_digest=current_input_digest)
    response['findings'], response['decision_model'] = display_review(
        response['findings'], response['decision_model'])
    return response


_REVIEW_FIELDS_SQL = """
SELECT r.id, r.task_id, r.input_hash, r.status, r.created_at, r.advisories,
       (SELECT COALESCE(jsonb_agg(
           (f.value - ARRAY['c1', 'model_trace', 'reuse_basis']) ||
           CASE WHEN jsonb_typeof(f.value -> 'c1_review') = 'object'
             THEN jsonb_build_object('c1_review',
               ((f.value -> 'c1_review') - ARRAY['trace', 'model_trace']) ||
               jsonb_build_object('trace',
                 (SELECT jsonb_agg(
                   CASE WHEN t.value ->> 'runtime_event' = 'external_source_receipts'
                     THEN (t.value - 'sources') || jsonb_build_object('sources', COALESCE(
                       (SELECT jsonb_agg(s.value)
                        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(t.value -> 'sources') = 'array'
                          THEN t.value -> 'sources' ELSE '[]'::jsonb END) s
                        WHERE s.value -> 'source_ref' IN (
                          SELECT jsonb_path_query(f.value, '$.evidence_refs[*].external_source_ref')
                          UNION SELECT jsonb_path_query(f.value, '$.c1_review.evidence_refs[*].external_source_ref')
                          UNION SELECT jsonb_path_query(f.value, '$.c1_review.subrule_results[*].evidence_refs[*].external_source_ref'))), '[]'::jsonb))
                     ELSE jsonb_build_object('analysis_issue', t.value -> 'analysis_issue') ||
                   CASE WHEN jsonb_typeof(t.value -> 'original_result') = 'object'
                     THEN jsonb_build_object('original_result', jsonb_strip_nulls(jsonb_build_object(
                       'status', t.value -> 'original_result' -> 'status',
                       'id', t.value -> 'original_result' -> 'id',
                       'reason', t.value -> 'original_result' -> 'reason',
                       'reminder', t.value -> 'original_result' -> 'reminder',
                       'risk_level', t.value -> 'original_result' -> 'risk_level',
                       'risk_reason', t.value -> 'original_result' -> 'risk_reason',
                       'subrule_results', CASE WHEN t.value -> 'original_result' -> 'subrule_results' = '[]'::jsonb THEN '[]'::jsonb ELSE NULL END)))
                     ELSE '{}'::jsonb END END)
                  FROM jsonb_array_elements(CASE
                    WHEN jsonb_typeof(f.value -> 'c1_review' -> 'trace') = 'array'
                    THEN f.value -> 'c1_review' -> 'trace' ELSE '[]'::jsonb END) t
                  WHERE jsonb_typeof(t.value -> 'analysis_issue') = 'string'
                    OR t.value ->> 'runtime_event' = 'external_source_receipts')))
             ELSE '{}'::jsonb END ORDER BY f.ordinality), '[]'::jsonb)
        FROM jsonb_array_elements(COALESCE(NULLIF(r.findings::jsonb, 'null'::jsonb), '[]'::jsonb)) WITH ORDINALITY f) AS findings,
       (COALESCE(NULLIF(r.decision_model::jsonb, 'null'::jsonb), '{}'::jsonb) - ARRAY['runs', 'calls', 'reuse_scope']) ||
           CASE WHEN jsonb_typeof(r.decision_model::jsonb -> 'field_resolution') = 'object'
             THEN jsonb_build_object('field_resolution', (r.decision_model::jsonb -> 'field_resolution') - 'model_trace')
             ELSE '{}'::jsonb END AS decision_model
FROM business_review_runs r WHERE r.task_id = :task_id ORDER BY r.id DESC LIMIT 1
"""


def review_for_display(db, task_id, *, include_audit=False):
    from .service import latest_review_run
    if include_audit:
        return latest_review_run(db, task_id)
    if db.bind.dialect.name == 'postgresql':
        row = db.execute(text(_REVIEW_FIELDS_SQL), {'task_id': task_id}).mappings().first()
    else:
        row = db.execute(select(models.BusinessReviewRun.id, models.BusinessReviewRun.task_id,
            models.BusinessReviewRun.input_hash, models.BusinessReviewRun.status,
            models.BusinessReviewRun.created_at, models.BusinessReviewRun.advisories,
            models.BusinessReviewRun.findings, models.BusinessReviewRun.decision_model)
            .where(models.BusinessReviewRun.task_id == task_id)
            .order_by(models.BusinessReviewRun.id.desc()).limit(1)).mappings().first()
    if row is None:
        return None
    findings, model = display_review(row['findings'], row['decision_model'])
    return SimpleNamespace(**{**row, 'findings': findings, 'decision_model': model},
                           reference_sources_projected=True)
