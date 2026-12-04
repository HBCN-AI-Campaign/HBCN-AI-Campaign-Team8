"""Append-only, human-entered Team9 report operations on the business event log."""
from copy import deepcopy

from fastapi import HTTPException

from . import models
from .business_review.service import input_fingerprint, is_current, lock_task_inputs

ACTION = "report_operations_saved"
SCHEMA = "report-operations/1"


def _current_run(db, task, run_id):
    run = (db.query(models.BusinessReviewRun)
           .filter_by(task_id=task.id, id=run_id).first())
    if run is None:
        raise HTTPException(404, "本案审核版本不存在。")
    latest = (db.query(models.BusinessReviewRun).filter_by(task_id=task.id)
              .order_by(models.BusinessReviewRun.id.desc()).first())
    if latest is None or latest.id != run.id:
        raise HTTPException(409, "仅可记录当前审核版本的运营反馈，请刷新。")
    if not is_current(run, task):
        raise HTTPException(409, "材料已变化，本轮结果已失效，请刷新。")
    return run


def _latest_event(db, task_id, run_id, finding_ids):
    rows = (db.query(models.BusinessReviewEvent)
            .filter_by(task_id=task_id, run_id=run_id, action=ACTION)
            .order_by(models.BusinessReviewEvent.id.desc()).all())
    wanted = set(finding_ids)
    return next((row for row in rows
                 if set((row.detail or {}).get("scope", {}).get("finding_ids") or []) == wanted), None)


def list_operations(db, task_id, run_id):
    """Return only append-only records bound to this task and its named run."""
    run = (db.query(models.BusinessReviewRun)
           .filter_by(task_id=task_id, id=run_id).first())
    if run is None:
        raise HTTPException(404, "本案审核版本不存在。")
    rows = (db.query(models.BusinessReviewEvent)
            .filter_by(task_id=task_id, run_id=run.id, action=ACTION)
            .order_by(models.BusinessReviewEvent.id.asc()).all())
    return {"run_id": run.id, "records": [
        {"event_id": row.id, "actor_id": row.actor_id, "created_at": row.created_at,
         **deepcopy(row.detail or {})} for row in rows]}


def append_operation(db, task, run, actor, *, finding_ids, subject_id=None,
                     payment_id=None, response_text="", needs_follow_up=None,
                     follow_up_text="", expected_input_hash, expected_event_id=None):
    """Append an explicit Maker note; never mutate findings, run status, or mail."""
    if actor.role != models.Role.OPERATOR or task.submitted_by != actor.id:
        raise HTTPException(403, "仅本案经办人可记录运营回复与跟进。")
    task = lock_task_inputs(db, task)
    if task.status == models.TaskStatus.COMPLETED:
        raise HTTPException(409, "已归档任务只读。")
    current_run = _current_run(db, task, run.id)
    if current_run.id != run.id or expected_input_hash != run.input_hash or expected_input_hash != input_fingerprint(task):
        raise HTTPException(409, "审核输入已变化，请刷新后重试。")
    if not isinstance(finding_ids, list) or not finding_ids or len(set(finding_ids)) != len(finding_ids):
        raise HTTPException(422, "请提供不重复的本轮审核项。")
    by_id = {item.get("finding_id"): item for item in (run.findings or [])}
    if any(not isinstance(fid, str) or fid not in by_id for fid in finding_ids):
        raise HTTPException(422, "审核项不属于本轮结果。")
    if needs_follow_up not in (None, True, False):
        raise HTTPException(422, "跟进状态只能是未记录、需要或无需跟进。")
    latest = _latest_event(db, task.id, run.id, finding_ids)
    if (latest.id if latest else None) != expected_event_id:
        raise HTTPException(409, "本组运营记录已变化，请刷新后核对；当前内容未覆盖。")
    subjects = {by_id[fid].get("subject_id") for fid in finding_ids}
    payments = {by_id[fid].get("payment_id") for fid in finding_ids}
    if len(subjects) != 1 or len(payments) != 1:
        raise HTTPException(422, "所选审核项涉及多个主体或支付对象，请分组记录。")
    actual_subject, actual_payment = next(iter(subjects)), next(iter(payments))
    if subject_id != actual_subject or payment_id != actual_payment:
        raise HTTPException(422, "主体或支付对象与本轮审核项不匹配。")
    detail = {"schema": SCHEMA,
        "scope": {"finding_ids": list(finding_ids), "subject_id": actual_subject, "payment_id": actual_payment},
        "response_text": response_text.strip(), "needs_follow_up": needs_follow_up,
        "follow_up_text": follow_up_text.strip(), "origin": "manual",
        "supersedes_event_id": latest.id if latest else None, "input_hash": run.input_hash}
    event = models.BusinessReviewEvent(run_id=run.id, task_id=task.id,
        finding_id=finding_ids[0] if len(finding_ids) == 1 else None,
        actor_id=actor.id, action=ACTION, reason="", detail=detail)
    db.add(event)
    db.flush()
    return {"event_id": event.id, "actor_id": event.actor_id,
            "created_at": event.created_at, **deepcopy(detail)}
