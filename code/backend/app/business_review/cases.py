"""Explicit local acceptance bindings; cases are verified against real task originals."""
import json
from pathlib import Path

from .. import models
from ..config import settings
from .service import _pdf_content_fingerprint


def case_bindings() -> list[dict]:
    """Optional acceptance bindings; a missing or unreadable manifest is not an error."""
    path = settings.BUSINESS_REVIEW_CASES_FILE
    if not path:
        return []
    manifest = Path(path)
    if not manifest.is_file():
        return []
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return []
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list):
        return []
    return [case for case in cases if isinstance(case, dict)
            and isinstance(case.get("task_code"), str)
            and isinstance(case.get("source_sha256"), list)]


def bound_case(db, binding: dict) -> dict:
    task = db.query(models.ReviewTask).filter_by(task_code=binding["task_code"]).first()
    result = {key: binding[key] for key in ("case_id", "title", "focus", "task_code")}
    result.update(status="unavailable", reason="关联任务不存在", document_count=0)
    if task is None:
        return result
    actual = []
    errors = []
    for doc in task.documents:
        audit = (doc.fields or {}).get("_parsing", {})
        expected = audit.get("source_sha256")
        actual.append(expected)
        if not expected or _pdf_content_fingerprint(doc.pdf_file) != expected:
            errors.append(doc.doc_code)
    if sorted(actual, key=str) != sorted(binding["source_sha256"], key=str):
        errors.append("CASE_MATERIAL_MISMATCH")
    result.update(document_count=len(task.documents), task_status=task.status.value)
    if errors:
        result.update(reason="原件缺失、变化或 Case 材料不匹配；请恢复对应原件后重试", error_code="CASE_SOURCE_UNVERIFIED")
    else:
        result.update(status="ready", reason="已关联真实材料并逐份核验 SHA-256", error_code=None)
    return result


def case_for_task(task) -> dict | None:
    for binding in case_bindings():
        if binding.get("task_code") == task.task_code:
            actual = [(doc.fields or {}).get("_parsing", {}).get("source_sha256") for doc in task.documents]
            if sorted(actual, key=str) == sorted(binding["source_sha256"], key=str):
                return binding
    return None
