"""Pure integration seam; no hooks into currently running review code."""
from copy import deepcopy

from .catalog import digest


def sdk_binding(snapshot, rule_id, finding_id, documents, *, document_ids=None):
    """Resolve by definition ID, never collapse repeated material finding IDs."""
    if snapshot.get("format") != "rule-settings-snapshot/1":
        raise ValueError("Unsupported rule settings snapshot")
    if 'definition_hash' in snapshot and snapshot['definition_hash'] != digest(snapshot.get('definition') or {}):
        raise ValueError('Rule set definition hash mismatch')
    rows = snapshot.get("rules") or {}
    if snapshot.get("snapshot_hash") != digest({key: [row["version"], row["content_hash"]]
                                               for key, row in sorted({**rows, **snapshot.get('deleted_rules', {})}.items())}):
        raise ValueError("Rule settings snapshot hash mismatch")
    row = rows.get(rule_id)
    if row is None:
        raise LookupError("No numbered rule revision for this business rule ID")
    if row.get('rule_set_id','disbursement') != snapshot.get('rule_set_id','disbursement'):
        raise ValueError('Rule set binding mismatch')
    definition = {key: value for key, value in row.items() if key not in {"version", "content_hash", "audit"}}
    if row.get("rule_id") != rule_id or digest(definition) != row["content_hash"]:
        raise ValueError("Rule revision content hash mismatch")
    refs, seen = [], set()
    from .system_fields import SYSTEM_FIELDS
    for dependency in row["dependencies"]:
        if dependency['field_key'] in SYSTEM_FIELDS:
            continue
        for doc in documents:
            if isinstance(doc, dict):
                identity, code, fields = doc.get("doc_id"), doc.get("type_code"), doc.get("fields") or {}
            else:
                identity, code, fields = doc.id, doc.type_code, doc.fields or {}
            code = getattr(code, "value", code)
            if (type(identity) is not int or identity < 1
                    or (document_ids is not None and identity not in document_ids)
                    or code != dependency["document_type"] or dependency["field_key"] not in fields):
                continue
            key = (identity, dependency["field_key"])
            if key not in seen:
                refs.append(dict(doc_id=identity, field_key=key[1]))
                seen.add(key)
    return dict(finding_id=finding_id, business_rule_id=rule_id, rule_version=row["version"],
        rule_content_hash=row["content_hash"], snapshot_hash=snapshot["snapshot_hash"],
        enabled=row["enabled"], skip_ai=not row["enabled"],
        description=row["description"], ai_prompt=row["ai_prompt"], importance=row["importance"],
        dependencies=deepcopy([d for d in row["dependencies"] if d['field_key'] not in SYSTEM_FIELDS]),
        data_dependencies=deepcopy(row.get("data_dependencies") or []),
        related_fields=refs, rule_revision=deepcopy(row),
        deterministic_policy="execute" if row["enabled"] else "skip_entire_check",
        evidence_scope="whole_authorized_task")


def finding_metadata(binding, ai_related_fields=()):
    """Persist this with each finding; readers must never join the current head."""
    allowed = {(ref["doc_id"], ref["field_key"]) for ref in binding["related_fields"]}
    filtered, seen = [], set()
    for ref in ai_related_fields:
        if (isinstance(ref, dict) and type(ref.get("doc_id")) is int
                and isinstance(ref.get("field_key"), str)
                and (ref["doc_id"], ref["field_key"]) in allowed
                and (ref["doc_id"], ref["field_key"]) not in seen):
            filtered.append(dict(doc_id=ref["doc_id"], field_key=ref["field_key"]))
            seen.add((ref["doc_id"], ref["field_key"]))
    return dict(rule_revision=deepcopy(binding["rule_revision"]),
                rule_settings_snapshot_hash=binding["snapshot_hash"],
                rule_settings_enabled=binding["enabled"],
                related_fields=deepcopy(binding["related_fields"]), ai_related_fields=filtered,
                field_association_source="versioned_rule_dependencies")
