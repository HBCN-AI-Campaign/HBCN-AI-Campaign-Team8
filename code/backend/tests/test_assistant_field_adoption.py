"""Offline checks for assistant attribution; no model or business database."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import assistant_collaboration, models
from app.assistant_models import AssistantMessageAuthor, AssistantRun
from app.routers.tasks import _assistant_field_origin, _check_assistant_expected_value
from app.schemas import DocFieldUpdate


class FakeDB:
    def __init__(self):
        self.message = SimpleNamespace(session_id=11, role="assistant", status="completed",
            citations=[{"reference_id": "E1", "source": "material", "page": 2}])
        self.author = SimpleNamespace(run_id="run-1")
        self.run = SimpleNamespace(id="run-1", session_id=11, status="completed")
        self.events = [SimpleNamespace(payload={"event": "task_context", "task_code": "CASE-1"})]

    def get(self, cls, key):
        return {models.AssistantMessage: self.message, AssistantMessageAuthor: self.author,
                AssistantRun: self.run}.get(cls)

    def query(self, cls):
        return self

    def filter_by(self, **kwargs):
        return self

    def all(self):
        return self.events


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(assistant_collaboration, "session_for_user", lambda *args: None)
    return FakeDB()


def update(**kwargs):
    return DocFieldUpdate(field_key="borrower", value="corrected",
        assistant_session_id=11, assistant_message_id=22, **kwargs)


def test_origin_uses_saved_citations_and_copies_them(db):
    result = _assistant_field_origin(db, object(), "CASE-1", update())
    assert result == {"session_id": 11, "message_id": 22, "run_id": "run-1",
                      "citations": [{"reference_id": "E1", "source": "material", "page": 2}]}
    db.message.citations[0]["page"] = 4
    assert result["citations"][0]["page"] == 2


@pytest.mark.parametrize("change", [
    lambda d: setattr(d.message, "session_id", 99),
    lambda d: setattr(d.message, "role", "user"),
    lambda d: setattr(d.message, "status", "partial"),
    lambda d: setattr(d.run, "session_id", 99),
    lambda d: setattr(d.run, "status", "running"),
    lambda d: setattr(d.events[0], "payload", {"event": "task_context", "task_code": "OTHER"}),
    lambda d: d.events.clear(),
    lambda d: setattr(d.message, "citations", []),
    lambda d: setattr(d.message, "citations", [{"reference_id": "E1", "library": "personal"}]),
])
def test_rejects_unverifiable_or_private_origins(db, change):
    change(db)
    with pytest.raises(HTTPException):
        _assistant_field_origin(db, object(), "CASE-1", update())


def test_existing_edit_unchanged_and_incomplete_pair_rejected(db):
    assert _assistant_field_origin(db, object(), "CASE-1", DocFieldUpdate(field_key="x")) is None
    with pytest.raises(HTTPException):
        _assistant_field_origin(db, object(), "CASE-1", DocFieldUpdate(field_key="x", assistant_session_id=11))


def test_session_permission_is_required(db, monkeypatch):
    def deny(*args):
        raise HTTPException(404, "no access")
    monkeypatch.setattr(assistant_collaboration, "session_for_user", deny)
    with pytest.raises(HTTPException) as error:
        _assistant_field_origin(db, object(), "CASE-1", update())
    assert error.value.status_code == 404


def test_adoption_rejects_stale_value_with_conflict(db):
    item = update(assistant_expected_present=True, assistant_expected_value="previous")
    with pytest.raises(HTTPException) as error:
        _check_assistant_expected_value({"borrower": "newer"}, item)
    assert error.value.status_code == 409


def test_adoption_distinguishes_absent_field_from_present_null(db):
    absent = update(assistant_expected_present=False, assistant_expected_value=None)
    _check_assistant_expected_value({}, absent)

    present_null = update(assistant_expected_present=True, assistant_expected_value=None)
    _check_assistant_expected_value({"borrower": None}, present_null)

    with pytest.raises(HTTPException) as error:
        _check_assistant_expected_value({}, present_null)
    assert error.value.status_code == 409

    missing_snapshot = DocFieldUpdate(field_key="borrower", assistant_session_id=11,
        assistant_message_id=22, assistant_expected_present=False)
    with pytest.raises(HTTPException) as error:
        _check_assistant_expected_value({}, missing_snapshot)
    assert error.value.status_code == 400
