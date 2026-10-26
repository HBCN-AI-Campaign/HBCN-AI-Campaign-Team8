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
    protected.update(row.field_key for row in doc.field_verifications)
    protected.update(key for key, audit in (parsing.get("fields") or {}).items()
                     if audit.get("status") == "confirmed" or fields.get(key) != audit.get("final_value"))
    return protected


def _resolve_cached_result(task, result, task_version, runner=None):
    """Opt-in field resolution on cached source evidence; never reruns OCR."""
    from ..parsing.pipeline import refresh_parse_result
    output = deepcopy(result)
    output.update(task_id=task.id, task_version=task_version)
    task_docs = {(doc.fields or {}).get("_parsing", {}).get("source_doc_code") or doc.doc_code: doc
                 for doc in task.documents}
    for document in output.get("documents") or []:
        bound = task_docs.get(document.get("doc_code"))
        if bound is None:
            continue
        fields = bound.fields or {}
        for machine in document.get("fields") or []:
            key = machine.get("key")
            if key in _protected_keys(bound):
                machine.update(value=fields.get(key), effective_value=fields.get(key), value_origin="human")
    output['documents'] = [document for document in output.get('documents') or []
                           if document.get('doc_code') in task_docs]
    return refresh_parse_result(output, resolve_with_ai=True, runner=runner)


def apply_document(doc, refreshed, *, actor_id):
    """Keep the original receipt/bindings; update only unoverridden machine fields."""
    fields = deepcopy(doc.fields or {})
    original = fields.get("_parsing") or {}
    if (refreshed.get("source_sha256") != original.get("source_sha256")
            or refreshed.get("pdf_file") != doc.pdf_file
            or refreshed.get("type_code") != getattr(doc.type_code, "value", doc.type_code)):
        raise ValueError(f"单据{doc.doc_code}的恢复结果与原件不匹配")
    sources = deepcopy(doc.field_sources or {})
    previous = current_parsing(fields)
    verified = effective_statuses(doc)
    protected = {item["field_key"] for item in fields.get("_field_edits") or [] if item.get("field_key")}
    human_keys = {row.field_key for row in doc.field_verifications}
    protected.update(human_keys)
    protected.update(key for key, audit in (previous.get("fields") or {}).items()
                     if audit.get("status") == "confirmed" or fields.get(key) != audit.get("final_value"))
    audit = {}
    for machine in refreshed.get("fields") or []:
        key = machine["key"]
        if key in protected:
            value = fields.get(key)
            imported = (original.get("fields") or {}).get(key) or {}
            import_confirmation_current = (key not in human_keys and imported.get("status") == "confirmed"
                and imported.get("confirmed_by") is not None and value == imported.get("final_value")
                and sources.get(key) == imported.get("source"))
            state = "confirmed" if verified.get(key) == "confirmed" or import_confirmation_current else "needs_review"
            # Keep the user's current source and value, including intentional None.
        else:
            value = machine.get("effective_value", machine.get("value"))
            state = machine.get("verification_status") or machine["status"]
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
    fields["_parsing_current"] = current
    fields["_rule_fields"] = project_rule_fields(getattr(doc.type_code, "value", doc.type_code), fields)
    changed = fields != (doc.fields or {}) or sources != (doc.field_sources or {})
    if changed:
        doc.fields = fields
        doc.field_sources = sources
    return changed


def refresh_task_documents(task, *, actor_id, resolve_with_ai=False, runner=None):
    """Refresh cached decisions; optional SDK field resolution never invokes OCR."""
    from .service import input_fingerprint
    results, changed = {}, []
    task_version = input_fingerprint(task)
    for doc in task.documents:
        original = (doc.fields or {}).get("_parsing") or {}
        run_id = original.get("run_id")
        if not run_id:
            continue
        if run_id not in results:
            results[run_id] = recover_run(run_id, task.submitted_by)
            if resolve_with_ai:
                # Validate original binding before sending any cached evidence to SDK.
                for bound in task.documents:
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
                        raise ValueError(f'单据{bound.doc_code}的恢复结果与原件不匹配')
                results[run_id] = _resolve_cached_result(task, results[run_id], task_version, runner)
    if resolve_with_ai and input_fingerprint(task) != task_version:
        raise ValueError("任务输入版本已变化，字段AI补全结果未应用，请刷新后重试")
    resolutions = {key: result.get("field_resolution") or {"model_trace": [], "errors": []}
                   for key, result in results.items()}
    for doc in task.documents:
        original = (doc.fields or {}).get("_parsing") or {}
        run_id = original.get("run_id")
        if not run_id:
            continue
        source_code = original.get("source_doc_code") or doc.doc_code
        matches = [item for item in results[run_id].get("documents", []) if item["doc_code"] == source_code]
        if len(matches) != 1:
            raise ValueError(f"恢复回执中找不到单据{doc.doc_code}")
        if apply_document(doc, matches[0], actor_id=actor_id):
            changed.append(doc.doc_code)
    if not results:
        raise ValueError("当前任务没有可恢复的解析回执")
    return {"changed_documents": changed,
            "decision_refresh": {key: result.get("decision_refresh", {}) for key, result in results.items()},
            "field_resolution": {"task_version": task_version, "by_run": resolutions,
                "model_trace": [trace for item in resolutions.values() for trace in item.get("model_trace", [])],
                "errors": [error for item in resolutions.values() for error in item.get("errors", [])]}}
