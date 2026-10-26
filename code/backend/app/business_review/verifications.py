"""人工核实层：与机器回执 `_parsing` 严格分离的人工终态记录。

设计契约见 `docs/business-review/人工核实层-接口设计-20261025.md`（架构师已确认）：

- `_parsing` 是**不可变机器证据**，建单后任何代码都不得改写；
- 本层**追加式**：同一 (单据, 字段) 再核实 = 新增一条，读当前态取 `id desc` 第一条
  （不按时间戳——同秒并发会乱），历史行保留，**不许无痕覆盖**；
- `status` 只允许 `confirmed` / `absent_in_source` / `masked_in_source`，
  且后两者**只解除"阻断比对"、不得作为通过依据**（消费该字段的规则应给 WARN/未核验）；
- 只能由**受鉴权的人工端点**写入；解析代码不得写本表。
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy.orm import Session

from .. import models
from ..models import VerificationStatus
from ..parsing.current import current_parsing

# absent_*/masked_* 必须带出处；confirmed 可空
_REQUIRE_SOURCE_REF = {VerificationStatus.ABSENT_IN_SOURCE, VerificationStatus.MASKED_IN_SOURCE}

_VALID = {s.value for s in VerificationStatus}
_BINDINGS_KEY = "_field_verification_bindings"


def _binding(doc, field_key: str) -> dict:
    """Bind the assertion to the current value and supplied source, without I/O."""
    fields = doc.fields or {}
    parsing = fields.get("_parsing") or {}
    audit = (parsing.get("fields") or {}).get(field_key) or {}
    payload = {
        "field_key": field_key,
        "value": fields.get(field_key),
        "source": (getattr(doc, "field_sources", None) or {}).get(field_key),
        "receipt_sha256": parsing.get("source_sha256"),
        "receipt_run_id": parsing.get("run_id"),
        "schema_version": parsing.get("schema_version"),
        "field_revision": (audit.get("machine") or {}).get("revision"),
        "pdf_file": getattr(doc, "pdf_file", None),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), default=str, allow_nan=False)
    return {"version": 1, "field_key": field_key,
            "sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest()}


def _loaded_records(doc) -> list:
    """Never cause an ORM lazy load from rule or evidence evaluation."""
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.exc import NoInspectionAvailable

    try:
        state = sa_inspect(doc)
    except NoInspectionAvailable:
        return list(getattr(doc, "field_verifications", None) or [])
    if "field_verifications" in state.unloaded:
        return []
    return list(doc.field_verifications or [])


def effective_statuses(doc, records=None) -> dict[str, str]:
    """Latest human assertion per field, only while its bound input is current.

    An expired latest assertion never revives an older confirmation. Legacy
    assertions without a binding are accepted only for unchanged machine values
    already recorded as accepted/confirmed; other legacy assertions need renewal.
    This function performs no SQL, file reads or network requests.
    """
    records = _loaded_records(doc) if records is None else records
    latest = {}
    for row in records:
        key = str(getattr(row, "field_key", "") or "")
        status = getattr(row, "status", None)
        status = getattr(status, "value", status)
        if not key or status not in _VALID:
            continue
        previous = latest.get(key)
        if previous is None or (getattr(row, "id", 0) or 0) >= (getattr(previous, "id", 0) or 0):
            latest[key] = row
    fields = doc.fields or {}
    bindings = fields.get(_BINDINGS_KEY) or {}
    result = {}
    for key, row in latest.items():
        saved = bindings.get(str(getattr(row, "id", "")))
        if saved is not None:
            current = saved == _binding(doc, key)
        else:
            audit = ((fields.get("_parsing") or {}).get("fields") or {}).get(key) or {}
            current = (audit.get("status") in {"accepted", "confirmed"}
                       and "final_value" in audit and fields.get(key) == audit["final_value"])
        if current:
            status = getattr(row, "status", None)
            result[key] = getattr(status, "value", status)
    return result


def parse_status(raw: str) -> VerificationStatus:
    if raw not in _VALID:
        raise ValueError(f"核实状态只能是 {'/'.join(sorted(_VALID))}")
    return VerificationStatus(raw)


def effective_rule_projection(doc) -> dict:
    """Overlay bound human facts for consumers; never rewrite saved machine mapping."""
    from ..parsing.rule_fields import project_rule_fields

    fields = doc.fields or {}
    projection = fields.get("_rule_fields")
    if not isinstance(projection, dict):
        type_code = getattr(doc, "type_code", "")
        projection = project_rule_fields(getattr(type_code, "value", type_code), fields)
    result = dict(projection)
    for key, decision in field_decisions(doc).items():
        if decision.get("auto_adopted"):
            result[key] = {**(result.get(key) or {}), "value": decision["suggested_value"],
                "status": "auto_adopted", "source_field_keys": [key], "source": decision["source"],
                "mapping_method": "confidence_auto_adoption", "issues": []}
    for key, status in effective_statuses(doc).items():
        if status != "confirmed" or fields.get(key) in (None, "", [], {}):
            continue
        entry = result.get(key)
        if not isinstance(entry, dict):
            continue
        result[key] = {**entry, "value": fields[key], "status": "confirmed",
                       "source_field_keys": [key],
                       "source": (getattr(doc, "field_sources", None) or {}).get(key),
                       "mapping_method": "human_confirmation", "issues": []}
    return result


def facility_dtos(documents):
    """Overlay current human facts onto a copy, never change machine receipts."""
    from ..parsing.facility import verified_dtos
    result = verified_dtos(documents)
    for doc, dto in zip(documents, result):
        effective = effective_statuses(doc)
        for field in dto["fields"]:
            key = field["key"]
            status = effective.get(key)
            if status == "confirmed":
                field["status"] = "confirmed"
                field["source"] = (doc.field_sources or {}).get(key)
            elif status in {"absent_in_source", "masked_in_source"}:
                field["status"] = "needs_review"
                field["value"] = None
    return result


def field_decisions(doc):
    """Expose provisional suggestions separately from current rule facts."""
    fields = doc.fields or {}
    audit = current_parsing(fields).get("fields") or {}
    verified = effective_statuses(doc)
    result = {}
    keys = {key for key in fields if not key.startswith("_")} | set(audit)
    for key in keys:
        entry = audit.get(key) or {}
        machine = entry.get("machine") or {}
        current = fields.get(key)
        state = verified.get(key) or entry.get("status") or "needs_review"
        parser_adopted = (machine.get("status") == "accepted" and
                          machine.get("adoption_basis") == "high_score_literal")
        if parser_adopted and key not in verified:
            state = machine.get("verification_status") or state
        if current not in (None, "", [], {}) and current != entry.get("final_value") and key not in verified:
            state = "needs_review"
        trusted = state in {"accepted", "confirmed"}
        nonempty = lambda value: value not in (None, "", [], {})
        suggestion = current if nonempty(current) else machine.get("suggested_value")
        source = (getattr(doc, "field_sources", None) or {}).get(key) if nonempty(current) else machine.get("source")
        issues = list(machine.get("issues") or [])
        candidates = [c for c in machine.get("candidates") or [] if isinstance(c, dict)
                      and not c.get("superseded") and nonempty(c.get("normalized_value"))]
        if not nonempty(suggestion):
            usable = [c for c in candidates if c.get("source") and not set(c.get("issues") or []) & {
                "RAW_VALUE_NOT_GROUNDED", "LIST_ITEM_NOT_GROUNDED", "ROW_CELL_NOT_GROUNDED"}]
            unique = {json.dumps(c["normalized_value"], sort_keys=True, ensure_ascii=False) for c in usable}
            if len(unique) == 1:
                suggestion, source = usable[0]["normalized_value"], usable[0]["source"]
                issues = list(usable[0].get("issues") or [])
        selected = next((c for c in candidates if c["normalized_value"] == suggestion and
                         c.get("adoption_basis") == "high_score_literal"), None) if parser_adopted else None
        selected = selected or next((c for c in candidates if c["normalized_value"] == suggestion), {})
        issues = list(dict.fromkeys([*issues, *(selected.get("issues") or [])]))
        if not source:
            source = selected.get("source")
        if not source and current == machine.get("suggested_value"):
            source = machine.get("source") or selected.get("source")
        method = selected.get("method") or machine.get("method")
        edited = any(isinstance(e, dict) and e.get("field_key") == key for e in fields.get("_field_edits") or [])
        origin = "human" if state == "confirmed" or edited else (
            "ai" if method in {"vision", "ocr_semantic", "llm"} else
            "code" if method in {"native", "regex", "deterministic", "code"} else "unknown")
        eligible = (nonempty(suggestion) and state not in {"absent_in_source", "masked_in_source"}
                    and (state == "confirmed" or not set(issues) & {
                        "RAW_VALUE_NOT_GROUNDED", "LIST_ITEM_NOT_GROUNDED", "ROW_CELL_NOT_GROUNDED"}))
        from ..config import settings
        from math import isfinite
        confidence = selected.get("confidence", machine.get("confidence", entry.get("confidence")))
        if confidence is None and isinstance(source, dict):
            confidence = source.get("confidence")
        if isinstance(confidence, bool):
            confidence = None
        try:
            confidence = float(confidence)
        except (TypeError, ValueError):
            confidence = None
        alternatives = {json.dumps(c["normalized_value"], sort_keys=True, ensure_ascii=False)
                        for c in candidates}
        disallowed = any(any(word in str(issue).upper() for word in (
            "CONFLICT", "NOT_GROUNDED", "MASK", "UNREADABLE", "MISSING", "INVALID",
            "MISMATCH", "DISAGREE", "NOT_CLEAR", "INCOMPLETE")) for issue in issues
            if issue != "EVIDENCE_BBOX_MISSING")
        proofs = [p for p in selected.get("evidence") or machine.get("evidence_refs") or machine.get("evidence") or [] if isinstance(p, dict)]
        if isinstance(source, dict):
            proofs.append(source)
        # Coordinates are for navigation. Grounding needs a real page and source
        # text supporting the value; a model's confidence alone never suffices.
        import re
        token = lambda value: re.sub(r"[^\w]", "", str(value).casefold())
        grounded = any(isinstance(p.get("page"), int) and not isinstance(p.get("page"), bool)
            and p["page"] >= 1 and p.get("text") and token(suggestion)
            and token(suggestion) in token(p["text"]) for p in proofs)
        auto_adopted = bool(eligible and not edited and not disallowed and (parser_adopted or len(alternatives) <= 1
            and (not alternatives or json.dumps(suggestion, sort_keys=True, ensure_ascii=False) in alternatives))
            and not current_parsing(fields).get("document_errors")
            and grounded and confidence is not None and isfinite(confidence)
            and 0 <= settings.BUSINESS_REVIEW_AUTO_ADOPT_CONFIDENCE <= confidence <= 1)
        result[key] = {
            "value": current, "suggested_value": suggestion,
            "effective_value": suggestion if auto_adopted else current if trusted else None,
            "working_value": suggestion if auto_adopted else current,
            "auto_adopted": auto_adopted, "confidence": confidence,
            "confidence_source": selected.get("confidence_source") or machine.get("confidence_source") or (
                "candidate" if "confidence" in selected else "machine" if "confidence" in machine else
                "receipt_field" if "confidence" in entry else "source"),
            "adoption_basis": machine.get("adoption_basis") if parser_adopted else "business_grounded_compatibility" if auto_adopted else None,
            "verification_issues": machine.get("verification_issues") or [],
            "verification_status": state,
            "selected_candidate_id": machine.get("selected_candidate_id"),
            "evidence_refs": machine.get("evidence_refs") or [],
            "source": source,
            "value_origin": origin, "analysis_eligible": eligible, "issues": issues,
            "scope": machine.get("scope"), "revision": machine.get("revision", 1),
        }
    return result


def validate(status: VerificationStatus, source_ref: str) -> None:
    """写前校验：absent_*/masked_* 必须给出处。路由可先整批校验再落库，避免半写。"""
    if status in _REQUIRE_SOURCE_REF and not (source_ref or "").strip():
        raise ValueError(
            f"{status.value} 必须给出处（source_ref）：原件不存在请填规格出处（如 "
            "字段识别（授信部分）.xlsx sheet1!A2:A16）；被 mask 请填组织方补足来源"
        )


def record(
    db: Session,
    *,
    task: models.ReviewTask,
    doc_id: int,
    field_key: str,
    status: VerificationStatus,
    basis_note: str = "",
    source_ref: str = "",
    actor: models.User,
) -> models.FieldVerification:
    """追加一条核实记录（永不覆盖历史）。返回新记录。"""
    validate(status, source_ref)
    # A write endpoint may load the document here; pure consumers never do so.
    from sqlalchemy import inspect as sa_inspect
    if "documents" not in sa_inspect(task).unloaded:
        doc = next((item for item in task.documents if item.id == doc_id), None)
    else:
        doc = db.get(models.Document, doc_id)
    if doc is None or doc.task_id != task.id:
        raise ValueError("核实单据不属于当前任务")
    binding = _binding(doc, field_key)
    row = models.FieldVerification(
        task_id=task.id,
        doc_id=doc_id,
        field_key=field_key,
        status=status,
        basis_note=(basis_note or "").strip(),   # 理由可空但必须留痕
        source_ref=(source_ref or "").strip(),
        actor_id=actor.id,
    )
    db.add(row)
    db.flush()
    fields = dict(doc.fields or {})
    bindings = dict(fields.get(_BINDINGS_KEY) or {})
    bindings[str(row.id)] = binding
    fields[_BINDINGS_KEY] = bindings
    doc.fields = fields
    db.flush()
    # The next service eager load must see this appended assertion even if the
    # collection was already loaded before record() was called.
    db.expire(doc, ["field_verifications"])
    return row


def latest_by_field(db: Session, task_id: int) -> dict[tuple[int, str], models.FieldVerification]:
    """当前有效态：每个 (doc_id, field_key) 取 id 最大的一条。"""
    rows = (
        db.query(models.FieldVerification)
        .filter_by(task_id=task_id)
        .order_by(models.FieldVerification.id.desc())
        .all()
    )
    latest: dict[tuple[int, str], models.FieldVerification] = {}
    for row in rows:
        latest.setdefault((row.doc_id, row.field_key), row)   # 先到的是 id 最大的
    return latest


def resolved_keys(db: Session, task_id: int) -> set[tuple[int, str]]:
    """门禁/规则两侧共用的"减去已核实字段"集合。

    契约：字段"已解决"＝机器状态 accepted/confirmed **或** 本层有记录。
    本函数只提供后半边；前半边仍在机器回执里。门禁的实现公式见设计 §一。
    """
    documents = db.query(models.Document).filter_by(task_id=task_id).all()
    latest = latest_by_field(db, task_id)
    return {(doc.id, key) for doc in documents
            for key in effective_statuses(doc, [row for (doc_id, _), row in latest.items()
                                                if doc_id == doc.id])}


def history_for(db: Session, task_id: int, doc_id: int, field_key: str) -> list[models.FieldVerification]:
    """某字段的全部历史（追加式，时间顺序）——供审计与界面展示。"""
    return (
        db.query(models.FieldVerification)
        .filter_by(task_id=task_id, doc_id=doc_id, field_key=field_key)
        .order_by(models.FieldVerification.id.asc())
        .all()
    )
