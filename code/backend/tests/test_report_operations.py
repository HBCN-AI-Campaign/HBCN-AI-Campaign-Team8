from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import models
from app import report_operations as ops


class Query:
    def __init__(self, rows):
        self.rows = rows
        self.filters = {}

    def filter_by(self, **kwargs):
        self.filters.update(kwargs)
        self.rows = [row for row in self.rows if all(getattr(row, key) == value for key, value in kwargs.items())]
        return self

    def order_by(self, *_):
        self.rows.sort(key=lambda row: row.id, reverse=True)
        return self

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows


class DB:
    def __init__(self, runs, events=()):
        self.runs, self.events, self.added = list(runs), list(events), []

    def query(self, model):
        return Query(self.runs if model is models.BusinessReviewRun else self.events)

    def add(self, item):
        self.added.append(item)

    def flush(self):
        for item in self.added:
            item.id = 99
            item.created_at = datetime.now(timezone.utc)


def fixture():
    finding = {"finding_id": "f-1", "subject_id": "s-1", "payment_id": "p-1", "status": "fail",
               "resolution": None}
    run = SimpleNamespace(id=7, task_id=3, input_hash="h1", findings=[finding], status="needs_review")
    task = SimpleNamespace(id=3, submitted_by=10, status=models.TaskStatus.PENDING, documents=[])
    actor = SimpleNamespace(id=10, role=models.Role.OPERATOR)
    db = DB([run])
    return db, task, run, actor, finding


def test_append_is_separate_from_finding_and_read_back(monkeypatch):
    db, task, run, actor, finding = fixture()
    monkeypatch.setattr(ops, "lock_task_inputs", lambda _db, value: value)
    monkeypatch.setattr(ops, "input_fingerprint", lambda _task: "h1")
    monkeypatch.setattr(ops, "is_current", lambda _run, _task: True)
    saved = ops.append_operation(db, task, run, actor, finding_ids=["f-1"], subject_id="s-1", payment_id="p-1",
        response_text="人工回复", needs_follow_up=False, follow_up_text="无需后续动作",
        expected_input_hash="h1", expected_event_id=None)
    assert saved["needs_follow_up"] is False
    assert saved["origin"] == "manual" and saved["scope"]["finding_ids"] == ["f-1"]
    assert run.status == "needs_review" and finding["status"] == "fail" and finding["resolution"] is None
    db.events.append(db.added[0])
    read = ops.list_operations(db, 3, 7)
    assert len(read["records"]) == 1 and read["records"][0]["event_id"] == 99


def test_unknown_follow_up_is_not_treated_as_false(monkeypatch):
    db, task, run, actor, _ = fixture()
    monkeypatch.setattr(ops, "lock_task_inputs", lambda _db, value: value)
    monkeypatch.setattr(ops, "input_fingerprint", lambda _task: "h1")
    monkeypatch.setattr(ops, "is_current", lambda _run, _task: True)
    saved = ops.append_operation(db, task, run, actor, finding_ids=["f-1"], subject_id="s-1", payment_id="p-1",
        expected_input_hash="h1")
    assert saved["needs_follow_up"] is None


def test_rejects_wrong_scope_and_stale_event(monkeypatch):
    db, task, run, actor, _ = fixture()
    monkeypatch.setattr(ops, "lock_task_inputs", lambda _db, value: value)
    monkeypatch.setattr(ops, "input_fingerprint", lambda _task: "h1")
    monkeypatch.setattr(ops, "is_current", lambda _run, _task: True)
    with pytest.raises(HTTPException) as exc:
        ops.append_operation(db, task, run, actor, finding_ids=["other"], subject_id="s-1", payment_id="p-1",
            expected_input_hash="h1")
    assert exc.value.status_code == 422
    prior = SimpleNamespace(id=44, task_id=3, run_id=7, action=ops.ACTION,
        detail={"scope": {"finding_ids": ["f-1"]}})
    db.events.append(prior)
    with pytest.raises(HTTPException) as exc:
        ops.append_operation(db, task, run, actor, finding_ids=["f-1"], subject_id="s-1", payment_id="p-1",
            expected_input_hash="h1", expected_event_id=None)
    assert exc.value.status_code == 409


def test_rejects_archived_task_and_non_current_run(monkeypatch):
    db, task, run, actor, _ = fixture()
    monkeypatch.setattr(ops, "lock_task_inputs", lambda _db, value: value)
    monkeypatch.setattr(ops, "input_fingerprint", lambda _task: "h1")
    monkeypatch.setattr(ops, "is_current", lambda _run, _task: True)
    task.status = models.TaskStatus.COMPLETED
    with pytest.raises(HTTPException) as exc:
        ops.append_operation(db, task, run, actor, finding_ids=["f-1"], subject_id="s-1", payment_id="p-1",
            expected_input_hash="h1")
    assert exc.value.status_code == 409
    task.status = models.TaskStatus.PENDING
    db.runs.append(SimpleNamespace(id=8, task_id=3, input_hash="h1", findings=[], status="needs_review"))
    with pytest.raises(HTTPException) as exc:
        ops.append_operation(db, task, run, actor, finding_ids=["f-1"], subject_id="s-1", payment_id="p-1",
            expected_input_hash="h1")
    assert exc.value.status_code == 409

