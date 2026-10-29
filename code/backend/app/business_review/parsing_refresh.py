"""Apply a re-adjudicated import receipt to an existing task, keeping human input."""
from copy import deepcopy

from ..parsing.current import current_parsing
from ..parsing.rule_fields import project_rule_fields
from .verifications import effective_statuses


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


def _resolve_cached_result(task, result, task_version, runner=None, document_id=None):
    """Resolve unfinished cached fields through the existing SDK; never rerun OCR."""
    from ..parsing.pipeline import has_field_resolution, resolve_parse_fields
    output = deepcopy(result)
    output.update(task_id=task.id, task_version=task_version)
    task_docs = {(doc.fields or {}).get("_parsing", {}).get("source_doc_code") or doc.doc_code: doc
                 for doc in task.documents if document_id is None or doc.id == document_id}
    for document in output.get("documents") or []:
        bound = task_docs.get(document.get("doc_code"))
        if bound is None:
            continue
        fields = bound.fields or {}
        current = current_parsing(fields).get('fields') or {}
        protected = _protected_keys(bound)
        receipt_keys = {item['key'] for item in document.get('fields') or []}
        # Frozen keys can have been instantiated after this original receipt.
        # Carry their completed decisions too, before the parser adds empty tasks.
        for key, audit in current.items():
            completed = audit.get('machine') or {}
            if key not in receipt_keys and (key in protected or
                    completed.get('method') == 'code_mapping' or
                    has_field_resolution(completed)):
                document.setdefault('fields', []).append({**deepcopy(completed), 'key': key})
        for machine in document.get("fields") or []:
            key = machine.get("key")
            completed = (current.get(key) or {}).get('machine') or {}
            if has_field_resolution(completed):
                machine.clear()
                machine.update(deepcopy(completed), key=key)
            if key in protected:
                machine.update(value=fields.get(key), effective_value=fields.get(key), value_origin="human")
    output['documents'] = [document for document in output.get('documents') or []
                           if document.get('doc_code') in task_docs]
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
    resolved = resolve_parse_fields(output, runner=tracked_runner)
    resolved['field_resolution']['errors'].extend(error
        for error in (result.get('field_resolution') or {}).get('errors') or []
        if error.get('code') == 'SOURCE_BINDING_MISMATCH')
    resolution = resolved.setdefault('field_resolution', {})
    failed = {item.get('id') for item in resolution.get('errors') or []}
    resolution['attempted_ids'] = list(dict.fromkeys(attempted))
    resolution['applied_ids'] = [f"{document['doc_code']}:{field['key']}"
        for document in resolved.get('documents') or [] for field in document.get('fields') or []
        if f"{document['doc_code']}:{field['key']}" in returned - failed
        and field.get('ai_resolution_applied') and field.get('value_origin') == 'ai']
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
            machine = {**deepcopy(old_audit.get('machine') or {}), 'key': key,
                       'value': value, 'effective_value': value, 'source': deepcopy(sources.get(key))}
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


def refresh_task_documents(task, *, actor_id, resolve_with_ai=False, runner=None, document_id=None):
    """Refresh cached decisions; optional SDK field resolution never invokes OCR."""
    from .service import input_fingerprint
    results, changed = {}, []
    documents = [doc for doc in task.documents if document_id is None or doc.id == document_id]
    if document_id is not None and not documents:
        raise ValueError('单据不属于当前任务')
    scope = {'mode': 'document' if document_id is not None else 'task',
             'document_ids': [doc.id for doc in documents],
             'doc_codes': [doc.doc_code for doc in documents]}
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
                                                       document_id=document_id)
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
