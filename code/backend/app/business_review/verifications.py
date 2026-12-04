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
from copy import deepcopy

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


def _effective_verifications(doc, records=None) -> dict:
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
            result[key] = row
    return result


def effective_statuses(doc, records=None) -> dict[str, str]:
    """Keep the existing status-only API, using the same current-bound records."""
    return {key: getattr(row.status, "value", row.status)
            for key, row in _effective_verifications(doc, records).items()}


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
    audits = current_parsing(fields).get('fields') or {}
    for key, decision in field_decisions(doc).items():
        machine = (audits.get(key) or {}).get('machine') or {}
        selected = 'value' in machine or 'effective_value' in machine
        if (decision.get("auto_adopted") or selected or decision.get('value_origin') == 'human'
                or decision.get('verification_status') in {'absent_in_source', 'masked_in_source'}):
            result[key] = {**(result.get(key) or {}), "value": decision["working_value"],
                "status": "auto_adopted" if decision.get('auto_adopted') else decision['verification_status'],
                "source_field_keys": [key], "source": decision["source"],
                "mapping_method": "selected_working_value", "issues": list(decision.get('issues') or [])}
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
    """Consume parser/SDK working values without a second business adoption gate."""
    import math
    fields = doc.fields or {}
    audits = current_parsing(fields).get('fields') or {}
    assertions = _effective_verifications(doc)
    verified = {key: getattr(row.status, "value", row.status)
                for key, row in assertions.items()}
    decisions = {}
    for key in ({k for k in fields if not k.startswith('_')} | set(audits)):
        audit = audits.get(key) or {}
        machine = audit.get('machine') or {}
        current = fields.get(key)
        edited = any(isinstance(e, dict) and e.get('field_key') == key for e in fields.get('_field_edits') or [])
        import_confirmed = (audit.get('status') == 'confirmed' and audit.get('confirmed_by') is not None
            and current == audit.get('final_value')
            and (getattr(doc, 'field_sources', None) or {}).get(key) == audit.get('source'))
        source_changed_after_receipt = 'final_value' in audit and current != audit.get('final_value')
        human = key in verified or edited or import_confirmed or source_changed_after_receipt
        # Explicit parser/AI selection wins; candidates themselves never become
        # an automatic choice here. Their selection belongs to the SDK adapter.
        chosen = machine.get('effective_value', machine.get('value'))
        selected_working = 'effective_value' in machine or 'value' in machine
        value = current if human else chosen if selected_working else current
        if verified.get(key) in {'absent_in_source', 'masked_in_source'}:
            value = None
        confidence = machine.get('confidence')
        if confidence is not None and (type(confidence) not in (int, float) or not math.isfinite(confidence) or not 0 <= confidence <= 1):
            confidence = None
        origin = 'human' if human else machine.get('value_origin') or (
            'ai' if machine.get('method') in {'vision', 'ocr_semantic', 'llm', 'sdk'} else 'code' if value is not None else 'unknown')
        source = (getattr(doc, 'field_sources', None) or {}).get(key)
        # A source for the machine's old value is not a source for a correction.
        # Confirming the same selected value can still retain its original box.
        machine_evidence_applies = not human or (selected_working and current == chosen)
        if not source and machine_evidence_applies:
            source = machine.get('source')
        # An explicit empty SDK reminder is not an older parser diagnostic.
        reminder = machine.get('reminder')
        if reminder is None:
            reminder = machine.get('issues') or []
        decisions[key] = dict(value=current, working_value=value, effective_value=value,
            suggested_value=machine.get('suggested_value', value), value_origin=origin,
            verification_status=verified.get(key) or ('confirmed' if import_confirmed else None)
                or ('needs_review' if human else None)
                or machine.get('verification_status') or audit.get('status') or 'needs_review',
            confidence=None if human else confidence, confidence_source=None if human else machine.get('confidence_source'), source=source,
            reason=machine.get('reason') or '', reminder=reminder,
            evidence_refs=(machine.get('evidence_refs') or []) if machine_evidence_applies else [],
            issues=machine.get('issues') or [],
            scope=machine.get('scope'), revision=machine.get('revision', 1),
            selected_candidate_id=machine.get('selected_candidate_id'),
            auto_adopted=not human and value not in (None, '', [], {}),
            analysis_eligible=(value not in (None, '', [], {}) or
                               machine.get('suggested_value') not in (None, '', [], {})),
            adoption_basis='selected_working_value',
            verification_issues=machine.get('verification_issues') or [])
        if human:
            assertion = assertions.get(key)
            basis_note = (getattr(assertion, 'basis_note', '') or '').strip()
            source_ref = (getattr(assertion, 'source_ref', '') or '').strip()
            # A machine explanation describes its own reading, not a later
            # human value. Preserve it explicitly as history without changing
            # the immutable parsing receipt or inventing a human explanation.
            decisions[key].update(reason=basis_note or source_ref, reminder=[],
                suggested_value=None, selected_candidate_id=None, scope=None,
                issues=[], verification_issues=[],
                human_verification=({
                    'id': assertion.id, 'status': verified[key], 'is_current': True,
                    'basis_note': basis_note, 'source_ref': source_ref,
                    'actor_id': getattr(assertion, 'actor_id', None),
                } if assertion is not None else None),
                machine_history=deepcopy({
                    'role': 'machine_interpretation_before_human_review',
                    'superseded_as_current_explanation': True,
                    'value': machine.get('value'), 'effective_value': machine.get('effective_value'),
                    'selected_value': chosen, 'reason': machine.get('reason') or '',
                    'reminder': reminder, 'issues': machine.get('issues') or [],
                    'verification_issues': machine.get('verification_issues') or [],
                    'suggested_value': machine.get('suggested_value'),
                    'selected_candidate_id': machine.get('selected_candidate_id'),
                    'scope': machine.get('scope'),
                    'value_differs_from_current': selected_working and chosen != value,
                }))
    return decisions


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
