"""Apply a re-adjudicated import receipt to an existing task, keeping human input."""
from copy import deepcopy

from ..parsing.current import current_parsing
from ..parsing.rule_fields import project_rule_fields
from .verifications import effective_statuses
from .review_configuration import scoped_task_review


def field_resolution_definitions_for_task(task, document):
    """Resolve allowed field keys against this task's frozen business definition."""
    from ..parsing.pipeline import field_resolution_definitions
    from ..parsing.review_registry import use_definition
    from .review_configuration import read_config

    config = read_config(task)
    definition = config.get('definition')
    if not definition:
        definition = ((getattr(document, 'fields', None) or {}).get('_parsing') or {}).get('review_definition')
    type_code = getattr(document.type_code, 'value', document.type_code)
    with use_definition(definition):
        return field_resolution_definitions(type_code)


def recover_run(run_id, owner_id):
    # Parser module owns this offline DTO function (22a6aa4 and its prerequisites).
    from ..parsing.jobs import recover_redecide_run
    return recover_redecide_run(run_id, owner_id)


def _protected_keys(doc):
    fields = doc.fields or {}
    parsing = current_parsing(fields)
    protected = {item["field_key"] for item in fields.get("_field_edits") or [] if item.get("field_key")}
    protected.update(effective_statuses(doc))
    protected.update(key for key, audit in (parsing.get("fields") or {}).items()
                     if audit.get("status") == "confirmed" or fields.get(key) != audit.get("final_value"))
    return protected


@scoped_task_review
def outdated_definition_document_ids(task):
    """Find stale saved AI definitions without SQL, PDF reads, OCR or model calls."""
    from ..parsing.pipeline import field_definition_is_current, field_resolution_definitions
    outdated = []
    for doc in task.documents:
        fields = doc.fields or {}
        if not (fields.get('_parsing') or {}).get('run_id'):
            continue
        protected = _protected_keys(doc)
        definitions = field_resolution_definitions(getattr(doc.type_code, 'value', doc.type_code))
        for key, audit in (current_parsing(fields).get('fields') or {}).items():
            machine = audit.get('machine') or {}
            if key in protected or key not in definitions or not machine:
                continue
            if not field_definition_is_current(machine, definitions[key]):
                outdated.append(doc.id)
                break
    return outdated


def _native_source_pages(bound, document, pending):
    """Read referenced pages, or native document text when no field scope exists.

    A missing candidate page does not mean the bound original lacks the field.
    Never OCR, infer coordinates, or modify the immutable receipt here.
    """
    from .adapter import document_path
    from ..parsing.cache import file_digest
    receipt = (bound.fields or {}).get('_parsing') or {}
    code = receipt.get('source_doc_code') or bound.doc_code
    def mismatch(reason):
        return [], [{'doc_code': code, 'code': 'SOURCE_BINDING_MISMATCH', 'reason': reason}]
    try:
        path = document_path(bound.pdf_file)
        if path is None:
            return mismatch('ORIGINAL_UNAVAILABLE_OR_INVALID_PATH')
        if file_digest(path) != receipt['source_sha256']:
            return mismatch('ORIGINAL_HASH_MISMATCH')
    except OSError:
        return mismatch('ORIGINAL_UNREADABLE')
    pages, issues, unscoped_keys = {}, [], []
    for field in pending:
        numbers = set()
        def visit(value):
            if isinstance(value, dict):
                if type(value.get('page')) is int:
                    numbers.add(value['page'])
                for key, child in value.items():
                    if key in {'pages', 'image_pages'} and isinstance(child, list):
                        numbers.update(number for number in child if type(number) is int)
                    # Old model decisions/raw responses cannot choose read scope.
                    if key not in {'ai_resolution', 'ai_resolution_history', 'resolution_attempt',
                                   'original', 'cell_sources', 'evidence_refs', 'value', 'normalized_value'}:
                        visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)
        visual = field.get('selective_visual_attempt') or field.get('selective_visual') or {}
        if visual:
            # This fresh layer was bound to immutable receipt blocks. Do not
            # let a legacy model's candidate.page select extra native pages.
            numbers.update(source['page'] for source in visual.get('ocr_sources') or []
                           if type(source.get('page')) is int)
        else:
            for key in ('candidates', 'row_results', 'table_scope'):
                visit(field.get(key))
        if not numbers:
            unscoped_keys.append(field['key'])
        for number in numbers:
            pages.setdefault(number, []).append(field['key'])
    if not pages and not unscoped_keys:
        return [], issues
    if path.suffix.lower() != '.pdf':
        return [], issues + [{'doc_code': code, 'code': 'NATIVE_SOURCE_NOT_PDF'}]
    native = []
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            # Read actual native text for the AI to locate the field itself.
            # Explicit but invalid page references still remain local gaps.
            for number in range(1, len(pdf.pages) + 1) if unscoped_keys else ():
                pages.setdefault(number, []).extend(unscoped_keys)
            for number, keys in sorted(pages.items()):
                if number < 1 or number > len(pdf.pages):
                    issues.append({'doc_code': code, 'page': number, 'field_keys': sorted(keys),
                                   'code': 'NATIVE_SOURCE_PAGE_OUT_OF_RANGE'})
                    continue
                try:
                    text = pdf.pages[number - 1].extract_text()
                    if not isinstance(text, str) or not text.strip():
                        issues.append({'doc_code': code, 'page': number, 'field_keys': keys,
                                       'code': 'NATIVE_SOURCE_PAGE_EMPTY'})
                        continue
                    native.append({'page': number, 'text': text, 'method': 'pdf_native_text',
                                   'source_sha256': receipt['source_sha256'], 'field_keys': sorted(keys)})
                except Exception as exc:
                    issues.append({'doc_code': code, 'page': number, 'field_keys': keys,
                                   'code': 'NATIVE_SOURCE_PAGE_FAILED', 'exception_type': type(exc).__name__})
    except Exception as exc:
        issues.append({'doc_code': code, 'code': 'NATIVE_SOURCE_READ_FAILED', 'exception_type': type(exc).__name__})
    return native, issues


def _resolve_cached_result(task, result, task_version, runner=None, document_id=None, document_ids=None,
                           field_keys=None):
    """Resolve unfinished cached fields through the existing SDK; never rerun OCR."""
    from ..parsing.pipeline import has_field_resolution, resolve_parse_fields, field_resolution_definitions
    from ..parsing.selective_visual import refresh_visual_sources
    output = deepcopy(result)
    from .review_configuration import read_config
    config = read_config(task)
    output.update(task_id=task.id, task_version=task_version,
                  privacy_enabled=config['privacy_enabled'], rule_set_id=config['rule_set_id'])
    task_docs = {(doc.fields or {}).get("_parsing", {}).get("source_doc_code") or doc.doc_code: doc
                 for doc in task.documents if (document_id is None or doc.id == document_id)
                 and (document_ids is None or doc.id in document_ids)}
    source_errors = [deepcopy(error) for error in (result.get('field_resolution') or {}).get('errors') or []
                     if error.get('code') == 'SOURCE_BINDING_MISMATCH']
    selected_keys = None if field_keys is None else set(field_keys)
    for document in output.get("documents") or []:
        bound = task_docs.get(document.get("doc_code"))
        if bound is None:
            continue
        fields = bound.fields or {}
        receipt = fields.get('_parsing') or {}
        if config.get('definition'):
            document['review_definition'] = deepcopy(config['definition'])
        if (document.get('pdf_file') != bound.pdf_file
                or document.get('type_code') != getattr(bound.type_code, 'value', bound.type_code)
                or not receipt.get('source_sha256') or document.get('source_sha256') != receipt['source_sha256']):
            source_errors.append({'doc_code': document['doc_code'], 'code': 'SOURCE_BINDING_MISMATCH',
                                  'reason': 'RECEIPT_BINDING_MISMATCH'})
            continue
        current = current_parsing(fields).get('fields') or {}
        protected = _protected_keys(bound)
        definitions = field_resolution_definitions(document['type_code'])
        receipt_keys = {item['key'] for item in document.get('fields') or []}
        # Frozen keys can have been instantiated after this original receipt.
        # Carry their completed decisions too, before the parser adds empty tasks.
        for key, audit in current.items():
            completed = audit.get('machine') or {}
            if key not in receipt_keys and (key in protected or
                    completed.get('method') == 'code_mapping' or
                    completed.get('ai_resolution') or completed.get('ai_resolution_applied')):
                document.setdefault('fields', []).append({**deepcopy(completed), 'key': key})
        for machine in document.get("fields") or []:
            key = machine.get("key")
            if selected_keys is not None and key not in selected_keys:
                continue
            completed = (current.get(key) or {}).get('machine') or {}
            # A successful visual read survives a later SDK failure too: reuse
            # its sources, while retaining the old working value and audit.
            attempt = completed.get('resolution_attempt') or {}
            visual_source = attempt if attempt.get('selective_visual') or attempt.get('selective_visual_attempt') else completed
            if visual_source.get('selective_visual') or visual_source.get('selective_visual_attempt'):
                completed = {**completed, **{name: deepcopy(visual_source[name]) for name in
                    ('candidates', 'row_results', 'table_scope', 'selective_visual', 'selective_visual_attempt', 'visual_field_resolution') if name in visual_source}}
            if completed.get('ai_resolution') or completed.get('ai_resolution_applied'):
                source = {name: deepcopy(machine[name]) for name in
                          ('candidates', 'row_results', 'table_scope') if name in machine}
                if completed.get('selective_visual') or completed.get('selective_visual_attempt'):
                    source.update({name: deepcopy(completed[name]) for name in
                        ('candidates', 'row_results', 'table_scope', 'selective_visual', 'selective_visual_attempt', 'visual_field_resolution') if name in completed})
                reusable = has_field_resolution({**completed, **source}, definitions.get(key), document)
                machine.clear()
                machine.update(deepcopy(completed), key=key)
                if key in (selected_keys or ()) or not reusable:
                    # The receipt supplies pre-SDK source evidence; the previous
                    # decision remains history and is excluded from the request.
                    machine.update(source)
            if key in protected:
                machine.update(value=fields.get(key), effective_value=fields.get(key), value_origin="human")
            elif completed.get('selective_visual') or completed.get('selective_visual_attempt'):
                machine.update({name: deepcopy(completed[name]) for name in
                    ('candidates', 'row_results', 'table_scope', 'selective_visual', 'selective_visual_attempt', 'visual_field_resolution') if name in completed})
        failures = ({} if selected_keys is not None else
                    refresh_visual_sources(bound, document, definitions, protected))
        fatal = [error for error in failures.values() if error['code'] == 'SOURCE_BINDING_MISMATCH']
        if fatal:
            source_errors.extend({**error, 'doc_code': document['doc_code']} for error in fatal)
            continue
        pending = [field for field in document.get('fields') or []
                   if field['key'] in definitions and (selected_keys is None or field['key'] in selected_keys)
                   and field.get('value_origin') != 'human'
                   and (selected_keys is not None or not has_field_resolution(field, definitions[field['key']], document))
                   and not (field.get('value') is not None and field.get('status') == 'accepted'
                            and field.get('method') == 'code_mapping'
                            and field['key'] not in (selected_keys or ())
                            and not field.get('selective_visual')
                            and field.get('adoption_basis') != 'high_score_literal')]
        if pending:
            native, issues = _native_source_pages(bound, document, pending)
            fatal = [issue for issue in issues if issue['code'] == 'SOURCE_BINDING_MISMATCH']
            if fatal:
                source_errors.extend(fatal)
                continue
            if native:
                document['source_text_pages'] = [*(document.get('source_text_pages') or []), *native]
            document['source_text_issues'] = issues
        elif 'source_text_issues' in current_parsing(fields):
            document['source_text_issues'] = deepcopy(current_parsing(fields)['source_text_issues'])
    output['documents'] = [document for document in output.get('documents') or []
                           if document.get('doc_code') in task_docs and not any(
                               error.get('doc_code') == document.get('doc_code') for error in source_errors)]
    attempted, returned = [], set()

    def tracked_runner(operation, payload):
        ids = [item['id'] for item in payload.get('items') or []]
        attempted.extend(ids)
        execute = runner
        if execute is None:
            from ..assistant_business import run_business_analysis
            execute = run_business_analysis
        response = execute(operation, payload)
        if isinstance(response, dict) and isinstance(response.get('items'), list):
            items = [item for item in response['items'] if isinstance(item, dict)]
            for identity in ids:
                matches = [item for item in items if item.get('id') == identity]
                if len(matches) == 1 and not matches[0].get('error'):
                    returned.add(identity)
        return response

    # recover_run already refreshed code decisions. Do not re-adjudicate completed
    # AI nulls or human input after restoring their current application markers.
    # This response describes this refresh's calls. Historical parse traces
    # remain in the original receipt, not in the new attempt's call list.
    output['field_resolution'] = {'model_trace': [], 'errors': []}
    resolved = resolve_parse_fields(output, runner=tracked_runner, field_keys=field_keys,
        force_field_keys=field_keys, allow_visual=field_keys is None)
    resolved['field_resolution']['errors'].extend(source_errors)
    resolution = resolved.setdefault('field_resolution', {})
    # Completed image-model decisions use the same apply/audit seam without a
    # redundant text-model call. They are new results, not cached-only fields.
    visual_ids = resolution.get('visual_decision_ids') or []
    attempted.extend(visual_ids)
    returned.update(visual_ids)
    failed = {item.get('id') for item in resolution.get('errors') or []}
    resolution['attempted_ids'] = list(dict.fromkeys(attempted))
    resolution['applied_ids'] = [f"{document['doc_code']}:{field['key']}"
        for document in resolved.get('documents') or [] for field in document.get('fields') or []
        if f"{document['doc_code']}:{field['key']}" in returned - failed
        and field.get('ai_resolution_applied') and field.get('value_origin') == 'ai']
    if selected_keys is not None:
        for document in resolved.get('documents') or []:
            document['fields'] = [field for field in document.get('fields') or []
                                  if field.get('key') in selected_keys]
    return resolved


def _resolution_failures(refreshed: dict) -> dict[str, dict]:
    """Index parser/SDK item failures so refresh never erases a working fact."""
    failures = {}
    resolution = refreshed.get("field_resolution") or {}
    for item in resolution.get("errors") or []:
        if isinstance(item, dict) and item.get("id"):
            failures[str(item["id"])] = item
    for item in refreshed.get("fields") or []:
        if isinstance(item, dict) and item.get("error"):
            failures[str(item.get("id") or item.get("key"))] = {
                "code": "SDK_FIELD_RESOLUTION_ITEM_ERROR", "detail": item.get("error")}
    return failures


def _document_resolution(resolution, source_code):
    """Project run diagnostics without copying other documents or unscoped errors.

    The caller retains the complete run resolution in the task-level summary.
    """
    prefix = f"{source_code}:"
    errors = []
    for error in resolution.get('errors') or []:
        doc_code, identity = error.get('doc_code'), error.get('id')
        if not doc_code and not identity:
            continue
        if doc_code and doc_code != source_code:
            continue
        if identity and (not isinstance(identity, str) or not identity.startswith(prefix)):
            continue
        errors.append(deepcopy(error))
    return {'errors': errors,
            **{key: [identity for identity in resolution.get(key) or []
                     if isinstance(identity, str) and identity.startswith(prefix)]
               for key in ('attempted_ids', 'applied_ids')}}


def apply_document(doc, refreshed, *, actor_id, resolution=None, resolve_with_ai=False):
    """Keep the original receipt/bindings; update only unoverridden machine fields."""
    from ..parsing.pipeline import has_field_resolution
    fields = deepcopy(doc.fields or {})
    original = fields.get("_parsing") or {}
    if (refreshed.get("source_sha256") != original.get("source_sha256")
            or refreshed.get("pdf_file") != doc.pdf_file
            or refreshed.get("type_code") != getattr(doc.type_code, "value", doc.type_code)):
        raise ValueError(f"单据{doc.doc_code}的恢复结果与原件不匹配")
    sources = deepcopy(doc.field_sources or {})
    previous = current_parsing(fields)
    source_code = original.get("source_doc_code") or doc.doc_code
    document_resolution = _document_resolution(resolution or refreshed.get("field_resolution") or {}, source_code)
    failures = _resolution_failures({**refreshed, "field_resolution": document_resolution})
    preserved, applied = [], []
    verified = effective_statuses(doc)
    protected = {item["field_key"] for item in fields.get("_field_edits") or [] if item.get("field_key")}
    human_keys = set(verified)
    protected.update(human_keys)
    protected.update(key for key, audit in (previous.get("fields") or {}).items()
                     if audit.get("status") == "confirmed" or fields.get(key) != audit.get("final_value"))
    audit = deepcopy(previous.get("fields") or {})
    for machine in refreshed.get("fields") or []:
        key = machine["key"]
        failure = failures.get(f"{source_code}:{key}") or failures.get(key)
        identity = f"{source_code}:{key}"
        cached_only = (resolve_with_ai and resolution is not None
                       and identity not in resolution.get('attempted_ids', []) and not failure
                       and has_field_resolution(machine))
        # The parser deliberately skips SDK requests for explicit code mappings.
        # No attempted SDK ID must not turn a new code fact into the old null.
        code_result = (resolve_with_ai and resolution is not None and not failure
                       and identity not in resolution.get('attempted_ids', [])
                       and machine.get('method') == 'code_mapping')
        if code_result:
            machine = {**machine, 'value_origin': 'code'}
        if resolve_with_ai and not cached_only and not code_result and not has_field_resolution(machine) and key not in protected:
            failure = failure or {"id": f"{source_code}:{key}", "code": "AI_FIELD_NO_APPLIED_RESULT"}
        current_value = fields.get(key)
        machine_value = machine.get("effective_value", machine.get("value"))
        # A failed/missing AI item, or an offline re-decision that rejected the
        # source, must leave an existing working fact and source untouched.
        preserve_failed = failure is not None
        preserve_empty_redecision = (not resolve_with_ai and current_value not in (None, "", [], {})
                                     and machine_value in (None, "", [], {}))
        if key in protected:
            value = fields.get(key)
            imported = (original.get("fields") or {}).get(key) or {}
            import_confirmation_current = (key not in human_keys and imported.get("status") == "confirmed"
                and imported.get("confirmed_by") is not None and value == imported.get("final_value")
                and sources.get(key) == imported.get("source"))
            state = "confirmed" if verified.get(key) == "confirmed" or import_confirmation_current else "needs_review"
            # Keep the user's current source and value, including intentional None.
        elif cached_only and key in fields and key in (previous.get('fields') or {}):
            value = current_value
            old_audit = (previous.get('fields') or {}).get(key) or {}
            state = old_audit.get('status') or 'needs_review'
            old_machine = deepcopy(old_audit.get('machine') or {})
            old_machine.pop('selective_visual_attempt', None)
            checked = machine if (machine.get('citation_check_version') == 'source-page-v1'
                and refreshed.get('doc_code') == source_code and has_field_resolution(old_machine)
                and machine.get('ai_resolution_basis') == old_machine.get('ai_resolution_basis')) else None
            machine = {**old_machine, 'key': key,
                       'value': value, 'effective_value': value, 'source': deepcopy(sources.get(key)),
                       **{name: deepcopy(machine[name]) for name in ('selective_visual_attempt',)
                          if name in machine}}
            if checked is not None:
                machine.update({name: deepcopy(checked[name]) for name in
                    ('evidence_refs', 'source', 'location_status', 'scope', 'citation_check_version')})
                source = {name: deepcopy(value) for name, value in (sources.get(key) or {}).items()
                          if name not in {'page', 'bbox'}}
                source.update(machine['source'] or {})
                machine['source'] = source or None
                if machine['source'] is None:
                    # Cached-only refresh can repair a dropped locator from the
                    # same immutable parse receipt without re-running OCR/AI.
                    from ..parsing.pipeline import _matching_candidate_source
                    candidate_source = _matching_candidate_source(
                        {'candidates': machine.get('candidates') or []},
                        {'data_type': machine.get('data_type')},
                        {'doc_code': source_code, 'source_sha256': original.get('source_sha256'),
                         'page_count': original.get('page_count')}, value)
                    if candidate_source is not None:
                        machine['source'] = candidate_source
                if isinstance(machine.get('ai_resolution'), dict):
                    machine['ai_resolution']['evidence_refs'] = deepcopy(machine['evidence_refs'])
                if machine['source'] is None:
                    sources.pop(key, None)
                else:
                    sources[key] = deepcopy(machine['source'])
        elif preserve_failed or preserve_empty_redecision:
            value = current_value
            old_audit = (previous.get("fields") or {}).get(key) or {}
            state = "needs_review"
            attempt = deepcopy(machine)
            failure = failure or {"id": f"{source_code}:{key}", "code": "OFFLINE_REDECISION_EMPTY"}
            machine = {**deepcopy(old_audit.get("machine") or {}),
                       "key": key, "value": value, "effective_value": value,
                       "source": deepcopy(sources.get(key)),
                       "verification_status": state, "status": state,
                       "resolution_error": deepcopy(failure), "resolution_attempt": attempt}
            preserved.append({"key": key, "error": deepcopy(failure),
                              "previous_status": old_audit.get("status")})
        else:
            value = machine_value
            state = machine.get("verification_status") or machine["status"]
            applied.append(key)
            fields[key] = value
            if machine.get("source") is not None:
                sources[key] = deepcopy(machine["source"])
            else:
                sources.pop(key, None)
        audit[key] = {**deepcopy((previous.get("fields") or {}).get(key) or {}),
                      "machine": deepcopy(machine), "status": state, "final_value": value}
    current = {**deepcopy(original), "fields": audit,
               "schema_version": refreshed.get("schema_version", original.get("schema_version")),
               "document_errors": deepcopy(refreshed.get("issues") or []),
               "unresolved_fields": [key for key, item in audit.items() if item["status"] in {"needs_review", "conflict"}],
               "unresolved_required": [key for key, item in audit.items()
                                       if item["machine"].get("required") and item["status"] not in {"accepted", "confirmed"}],
               "page_diagnostics": deepcopy(refreshed.get("page_diagnostics") or []),
               "field_diagnostics": deepcopy(refreshed.get("field_diagnostics") or [])}
    if 'source_text_issues' in refreshed:
        current['source_text_issues'] = deepcopy(refreshed['source_text_issues'])
    # A field-only refresh is not a new visual read. Preserve prior same-source
    # observations; a later completed full visual read can add independent facts.
    prior=previous if previous.get('source_sha256')==original.get('source_sha256') else original
    observations=[deepcopy(item) for item in prior.get('visual_observations') or []
                  if isinstance(item,dict) and item.get('source_sha256')==original.get('source_sha256')]
    for observation in refreshed.get('visual_observations') or []:
        if (isinstance(observation,dict) and observation.get('source_sha256')==original.get('source_sha256')
                and observation not in observations):
            observations.append(deepcopy(observation))
    if observations:
        current['visual_observations']=observations
    if resolution is not None or refreshed.get("field_resolution") or preserved:
        current["field_resolution"] = {"status": "partial_error" if preserved or document_resolution['errors'] else "completed",
            "actor_id": actor_id, "applied_fields": applied, "preserved_fields": preserved,
            "attempted_ids": document_resolution['attempted_ids'],
            "applied_ids": [f"{source_code}:{key}" for key in applied
                            if f"{source_code}:{key}" in (resolution or {}).get('applied_ids', [])],
            "errors": document_resolution['errors']}
    if (not document_resolution['attempted_ids'] and not document_resolution['errors'] and not preserved
            and sources == (doc.field_sources or {})
            and {key: value for key, value in current.items() if key != 'field_resolution'}
                == {key: value for key, value in previous.items() if key != 'field_resolution'}):
        # No new attempt, field assessment or source change: keep the receipt's
        # last field-application audit. The caller records this empty refresh
        # separately as an event; it must not manufacture a material version.
        if 'field_resolution' in previous:
            current['field_resolution'] = deepcopy(previous['field_resolution'])
        else:
            current.pop('field_resolution', None)
    fields["_parsing_current"] = current
    fields["_rule_fields"] = project_rule_fields(getattr(doc.type_code, "value", doc.type_code), fields)
    changed = fields != (doc.fields or {}) or sources != (doc.field_sources or {})
    if changed:
        doc.fields = fields
        doc.field_sources = sources
    return changed


def prepare_field_refresh_snapshot(db, task):
    """Freeze the existing task inputs without starting a review or changing status."""
    from types import SimpleNamespace
    from .. import models
    from .service import eager_load_verifications, input_fingerprint, latest_review_run, lock_task_inputs
    task = lock_task_inputs(db, task)
    if task.status == models.TaskStatus.COMPLETED:
        raise ValueError('已归档任务不能刷新解析字段')
    eager_load_verifications(db, task)

    def snapshot(row):
        return SimpleNamespace(**{column.key: deepcopy(getattr(row, column.key))
                                  for column in row.__table__.columns})

    detached = snapshot(task)
    detached.documents = []
    for document in task.documents:
        copied = snapshot(document)
        copied.field_verifications = [snapshot(item) for item in document.field_verifications]
        detached.documents.append(copied)
    current = latest_review_run(db, task.id)
    previous = snapshot(current) if current else None
    digest = input_fingerprint(detached)
    db.commit()
    return detached, digest, previous


def persist_field_refresh(db, snapshot, digest, previous, actor_id, refreshed, *, execution_id=None,
                          cached_only=False):
    """Save only selected cached field decisions; keep the prior review untouched."""
    from .. import models
    from .service import input_fingerprint, latest_review_run, lock_task_inputs
    task = lock_task_inputs(db, db.get(models.ReviewTask, snapshot.id))
    current = latest_review_run(db, task.id)
    if (task.status == models.TaskStatus.COMPLETED or input_fingerprint(task) != digest
            or (current.id if current else None) != (previous.id if previous else None)):
        db.rollback()
        raise ValueError('材料或审核版本已更新；本次字段结果未写回')
    if execution_id:
        from ..execution.service import assert_current_execution
        assert_current_execution(db)
    saved_by_id = {document.id: document for document in task.documents}
    changed_ids = set(refreshed.get('scope', {}).get('document_ids') or [])
    for document in snapshot.documents:
        if document.id not in changed_ids:
            continue
        saved = saved_by_id[document.id]
        fields = deepcopy(document.fields or {})
        for key in ('_field_edits', '_field_verification_bindings'):
            if key in (saved.fields or {}):
                fields[key] = deepcopy(saved.fields[key])
        saved.fields = fields
        saved.field_sources = deepcopy(document.field_sources or {})
    changed_documents = refreshed.get('changed_documents') or []
    if changed_documents or cached_only:
        from .pending_changes import record_input_change
        if changed_documents:
            record_input_change(db, task, actor_id, {'kind': 'fields',
                'doc_codes': changed_documents, 'field_keys': refreshed.get('scope', {}).get('field_keys') or [],
                'parse_document_ids': []})
        if current is not None:
            detail = deepcopy(refreshed.get('field_resolution') or {})
            detail['cached_only'] = bool(cached_only)
            if cached_only:
                from .parse_quality_projection import build_source_checks
                from .service import _parse_quality_findings
                current_diagnostic_ids = {item.get('finding_id') for item in _parse_quality_findings(task)}
                detail['current_source_checks'] = build_source_checks(
                    current, task.documents, cached_only=True,
                    current_diagnostic_ids=current_diagnostic_ids,
                    document_ids=refreshed.get('scope', {}).get('document_ids'),
                    field_keys=refreshed.get('scope', {}).get('field_keys'))
            db.add(models.BusinessReviewEvent(run_id=current.id, task_id=task.id, actor_id=actor_id,
                action='resolve_fields_ai', reason='显式整理指定识别字段；未自动重审',
                detail=detail))
    return task, current


@scoped_task_review
def refresh_task_documents(task, *, actor_id, resolve_with_ai=False, runner=None, document_id=None,
                           document_ids=None, field_keys=None):
    """Refresh cached decisions; optional SDK field resolution never invokes OCR."""
    from .service import input_fingerprint
    results, changed = {}, []
    documents = [doc for doc in task.documents if (document_id is None or doc.id == document_id)
                 and (document_ids is None or doc.id in document_ids)]
    if document_id is not None and not documents:
        raise ValueError('单据不属于当前任务')
    if field_keys is not None:
        if document_id is None or document_ids is not None or not documents or not field_keys:
            raise ValueError('单字段刷新必须指定单据和字段')
        from ..parsing.pipeline import field_resolution_definitions
        definitions = field_resolution_definitions(getattr(documents[0].type_code, 'value', documents[0].type_code))
        unknown = set(field_keys) - set(definitions)
        if unknown:
            raise ValueError('选择的字段不属于当前单据')
    scope = {'mode': 'document' if document_id is not None or document_ids is not None else 'task',
             'document_ids': [doc.id for doc in documents],
             'doc_codes': [doc.doc_code for doc in documents]}
    if field_keys is not None:
        scope['field_keys'] = sorted(set(field_keys))
    task_version = input_fingerprint(task)
    for doc in documents:
        original = (doc.fields or {}).get("_parsing") or {}
        run_id = original.get("run_id")
        if not run_id:
            continue
        if run_id not in results:
            try:
                results[run_id] = recover_run(run_id, task.submitted_by)
            except (OSError, ValueError) as exc:
                results[run_id] = {'documents': [], 'field_resolution': {'model_trace': [],
                    'errors': [{'run_id': run_id, 'code': 'SOURCE_RECEIPT_UNAVAILABLE',
                                'exception_type': type(exc).__name__}]}}
                continue
            if resolve_with_ai:
                # Validate original binding before sending any cached evidence to SDK.
                for bound in documents:
                    receipt = (bound.fields or {}).get('_parsing') or {}
                    if receipt.get('run_id') != run_id:
                        continue
                    source_code = receipt.get('source_doc_code') or bound.doc_code
                    matches = [item for item in results[run_id].get('documents', [])
                               if item.get('doc_code') == source_code]
                    if len(matches) != 1 or (
                        matches[0].get('source_sha256') != receipt.get('source_sha256') or
                        matches[0].get('pdf_file') != bound.pdf_file or
                        matches[0].get('type_code') != getattr(bound.type_code, 'value', bound.type_code)):
                        results[run_id].setdefault('field_resolution', {}).setdefault('errors', []).append(
                            {'doc_code': source_code, 'code': 'SOURCE_BINDING_MISMATCH'})
                        results[run_id]['documents'] = [item for item in results[run_id].get('documents', [])
                                                       if item.get('doc_code') != source_code]
                results[run_id] = _resolve_cached_result(task, results[run_id], task_version, runner,
                    document_id=document_id, document_ids=[bound.id for bound in documents
                        if ((bound.fields or {}).get('_parsing') or {}).get('run_id') == run_id],
                    field_keys=field_keys)
    if resolve_with_ai and input_fingerprint(task) != task_version:
        raise ValueError("任务输入版本已变化，字段AI补全结果未应用，请刷新后重试")
    resolutions = {key: result.get("field_resolution") or {"model_trace": [], "errors": []}
                   for key, result in results.items()}
    applied_ids = []
    partial = False
    for doc in documents:
        original = (doc.fields or {}).get("_parsing") or {}
        run_id = original.get("run_id")
        if not run_id:
            continue
        source_code = original.get("source_doc_code") or doc.doc_code
        matches = [item for item in results[run_id].get("documents", []) if item["doc_code"] == source_code]
        if len(matches) != 1:
            if any(error.get('code') == 'SOURCE_RECEIPT_UNAVAILABLE' or
                   (error.get('code') == 'SOURCE_BINDING_MISMATCH' and error.get('doc_code') == source_code)
                   for error in resolutions[run_id].get('errors', [])):
                continue
            raise ValueError(f"恢复回执中找不到单据{doc.doc_code}")
        if apply_document(doc, matches[0], actor_id=actor_id,
                          resolution=resolutions[run_id] if resolve_with_ai else None,
                          resolve_with_ai=resolve_with_ai):
            changed.append(doc.doc_code)
        summary = current_parsing(doc.fields or {}).get('field_resolution') or {}
        applied_ids.extend(summary.get('applied_ids') or [])
        partial = partial or summary.get('status') == 'partial_error'
    if resolve_with_ai:
        for resolution in resolutions.values():
            resolution['applied_ids'] = [identity for identity in resolution.get('applied_ids', [])
                                         if identity in applied_ids]
    if not results:
        raise ValueError("当前任务没有可恢复的解析回执")
    return {"changed_documents": changed, "scope": scope,
            "decision_refresh": {key: result.get("decision_refresh", {}) for key, result in results.items()},
            "field_resolution": {"task_version": task_version, "by_run": resolutions, "scope": scope,
                "status": "partial_error" if partial or any(item.get("errors") for item in resolutions.values()) else "completed",
                "attempted_ids": [identity for item in resolutions.values() for identity in item.get('attempted_ids', [])],
                "applied_ids": [identity for item in resolutions.values() for identity in item.get('applied_ids', [])],
                "model_trace": [trace for item in resolutions.values() for trace in item.get("model_trace", [])],
                "errors": [error for item in resolutions.values() for error in item.get("errors", [])]}}
