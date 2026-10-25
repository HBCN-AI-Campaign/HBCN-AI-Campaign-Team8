from __future__ import annotations

from typing import Any

from . import models
from .rule_engine.rule_meta import get_rule_meta


def _status_value(status: Any) -> str:
    return status.value if hasattr(status, "value") else str(status)


def _detail_rows(detail: Any) -> list[list[Any]]:
    return [row for row in (detail or []) if isinstance(row, list) and row]


def _field_id_by_doc_and_key(task) -> dict[tuple[int, str], int]:
    out: dict[tuple[int, str], int] = {}
    for doc in task.documents:
        for field in doc.doc_fields:
            out[(doc.id, field.field_key)] = field.id
    return out


def _row_has_real_source(row: list[Any]) -> bool:
    source = row[3] if len(row) > 3 and isinstance(row[3], dict) else {}
    return bool(source.get("doc_id") and source.get("field_key"))


def _operand_from_row(row: list[Any], operand_no: int, field_ids: dict[tuple[int, str], int]) -> models.RuleResultOperand:
    label = row[0] if len(row) > 0 else None
    value = row[1] if len(row) > 1 else None
    source = row[3] if len(row) > 3 and isinstance(row[3], dict) else {}
    doc_id = source.get("doc_id")
    field_key = source.get("field_key")
    return models.RuleResultOperand(
        operand_no=operand_no,
        role="base" if operand_no == 1 else "compare",
        doc_id=doc_id,
        doc_type=source.get("doc_type") or source.get("type_code"),
        doc_code=source.get("doc_code"),
        field_key=field_key,
        field_name=str(label) if label is not None else None,
        field_value=value,
        field_id=field_ids.get((doc_id, field_key)) if doc_id and field_key else None,
    )


def build_check_result(task, result) -> models.CheckResult:
    """Convert a rule engine result into the DB shape, including 1..N operands."""
    meta = get_rule_meta(result.rule_id) or {}
    rows = _detail_rows(result.detail)
    field_ids = _field_id_by_doc_and_key(task)
    source_rows = [row for row in rows if _row_has_real_source(row)]
    has_missing_source = len(source_rows) < len(rows)
    operands = [
        _operand_from_row(row, idx, field_ids)
        for idx, row in enumerate(source_rows, start=1)
    ]
    operand_count = len(operands)
    has_missing_operand = has_missing_source or any(
        operand.field_value in (None, "") for operand in operands
    )
    compare_type = (
        "single" if operand_count <= 1
        else "pairwise" if operand_count == 2
        else "multi"
    )
    first = operands[0] if operand_count > 0 else None
    second = operands[1] if operand_count > 1 else None
    return models.CheckResult(
        task_id=task.id,
        rule_id=result.rule_id,
        rule_name=result.rule_name,
        dimension=result.dimension,
        status="warn" if has_missing_operand else _status_value(result.status),
        why=result.why,
        suggestion=result.suggestion,
        detail=result.detail,
        short_name=meta.get("short_name") or (first.field_name if first else result.rule_name),
        rule_text=meta.get("rule_text") or result.why or result.rule_name,
        doc1_id=first.doc_id if first else None,
        doc1_type=first.doc_type if first else meta.get("doc1_type"),
        field1_key=first.field_key if first else None,
        field1_name=first.field_name if first else None,
        value1=first.field_value if first else None,
        doc2_id=second.doc_id if second else None,
        doc2_type=second.doc_type if second else meta.get("doc2_type"),
        field2_key=second.field_key if second else None,
        field2_name=second.field_name if second else None,
        value2=second.field_value if second else None,
        compare_type=compare_type,
        operand_count=operand_count,
        rule_logic=meta.get("rule_text") or result.why or result.rule_name,
        operands=operands,
    )


def result_to_out(result, out_cls):
    status_value = result.status.value if hasattr(result.status, "value") else result.status
    return out_cls(
        rule_id=result.rule_id,
        rule_name=result.rule_name,
        dimension=result.dimension,
        compare_type=result.compare_type or "",
        operand_count=result.operand_count or len(result.operands or []),
        rule_logic=result.rule_logic or result.rule_text or result.why or result.rule_name,
        status=status_value,
        why=result.why,
        suggestion=result.suggestion,
        detail=result.detail,
        operands=sorted(result.operands or [], key=lambda item: item.operand_no),
        short_name=result.short_name or result.field1_name or result.rule_name,
        rule_text=result.rule_text or result.rule_logic or result.why or result.rule_name,
        doc1_type=result.doc1_type or "",
        doc2_type=result.doc2_type or "",
    )