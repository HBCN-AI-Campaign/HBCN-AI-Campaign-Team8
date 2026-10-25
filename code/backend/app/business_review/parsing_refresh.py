"""Apply a re-adjudicated import receipt to an existing task, keeping human input."""
from copy import deepcopy

from ..parsing.current import current_parsing
from ..parsing.rule_fields import project_rule_fields
from .verifications import effective_statuses


def recover_run(run_id, owner_id):
    # Parser module owns this offline DTO function (22a6aa4 and its prerequisites).
    from ..parsing.jobs import recover_redecide_run
    return recover_redecide_run(run_id, owner_id)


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


def refresh_task_documents(task, *, actor_id):
    """Resolve each original run once; do not upload, OCR, model-call or write receipts."""
    results, changed = {}, []
    for doc in task.documents:
        original = (doc.fields or {}).get("_parsing") or {}
        run_id = original.get("run_id")
        if not run_id:
            continue
        if run_id not in results:
            results[run_id] = recover_run(run_id, task.submitted_by)
        source_code = original.get("source_doc_code") or doc.doc_code
        matches = [item for item in results[run_id].get("documents", []) if item["doc_code"] == source_code]
        if len(matches) != 1:
            raise ValueError(f"恢复回执中找不到单据{doc.doc_code}")
        if apply_document(doc, matches[0], actor_id=actor_id):
            changed.append(doc.doc_code)
    if not results:
        raise ValueError("当前任务没有可恢复的解析回执")
    return {"changed_documents": changed,
            "decision_refresh": {key: result.get("decision_refresh", {}) for key, result in results.items()}}
