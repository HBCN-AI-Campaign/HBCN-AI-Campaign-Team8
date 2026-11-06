"""Small, best-effort progress receipts; never publish partial business results."""
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
import json
import logging
import time

from sqlalchemy import cast, func, literal, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from ..models import ExecutionRequest

_reporter = ContextVar('execution_progress_reporter', default=None)
_LOG = logging.getLogger(__name__)


def report_progress(phase, label, **details):
    reporter = _reporter.get()
    if reporter is not None:
        reporter.report(phase, label, **details)


class ProgressRecorder:
    def __init__(self, engine, execution_id):
        self.engine, self.execution_id = engine, execution_id
        self.snapshot = {}
        self.last_write = 0
        self.disabled = False

    def report(self, phase, label, **details):
        if self.disabled:
            return
        now = datetime.now(timezone.utc).isoformat()
        previous = self.snapshot
        # A phase change must not carry a previous stage's denominator/active work.
        snapshot = dict(previous) if previous.get('phase') == phase else {}
        snapshot.update(phase=phase, label=label, updated_at=now,
                        started_at=previous.get('started_at', now))
        snapshot.update({k: deepcopy(v) for k, v in details.items()
                         if k in {'total', 'completed', 'active', 'last_completed'}})
        self.snapshot = snapshot
        # Page-level OCR callbacks can be frequent. Never write on a timer alone.
        if (phase == previous.get('phase') and snapshot.get('completed') == previous.get('completed')
                and [item.get('id') for item in snapshot.get('active', [])]
                    == [item.get('id') for item in previous.get('active', [])]
                and time.monotonic() - self.last_write < 1):
            return
        try:
            from .service import assert_current_execution
            with Session(self.engine) as db, db.begin():
                assert_current_execution(db)
                encoded = json.dumps(snapshot, ensure_ascii=False)
                result = ExecutionRequest.result
                if self.engine.dialect.name == 'postgresql':
                    base = func.coalesce(func.nullif(cast(result, JSONB), cast(literal('null'), JSONB)),
                                         cast(literal('{}'), JSONB))
                    value = cast(func.jsonb_set(base,
                        '{progress}', cast(literal(encoded), JSONB)), result.type)
                else:
                    value = func.json_set(func.coalesce(func.nullif(result, 'null'), literal('{}')),
                                          '$.progress', func.json(encoded))
                db.execute(update(ExecutionRequest).where(ExecutionRequest.id == self.execution_id)
                           .values(result=value).execution_options(synchronize_session=False))
            self.last_write = time.monotonic()
        except Exception as exc:
            # A display failure cannot stop OCR/review or retry model work.
            self.disabled = True
            _LOG.warning('progress_unavailable %s', type(exc).__name__)
