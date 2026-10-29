"""Transaction-bound acceptance and read-only projections of native queue facts."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import re
import traceback
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ..config import settings
from ..models import ExecutionRequest, ParsingTaskSubmission
from .queue import QUEUE, TASK, get_queue_app
from .registry import current_job, get_handler

STATUS = {'todo': 'queued', 'doing': 'running', 'succeeded': 'completed', 'failed': 'failed',
          'cancelled': 'interrupted', 'aborted': 'interrupted', 'aborting': 'running'}
_LOG = logging.getLogger(__name__)


class ExecutionFailure(RuntimeError):
    """Only structured, scrubbed diagnostics reach queue logs and the UI."""


def _diagnostic(exc, data, job):
    from pathlib import Path
    from sqlalchemy.exc import SQLAlchemyError
    from fastapi import HTTPException
    chain = []
    while exc.__cause__ is not None and len(chain) < 5:
        chain.append(type(exc).__name__)
        exc = exc.__cause__
    code = getattr(exc, 'code', None)
    if isinstance(exc, HTTPException) and isinstance(exc.detail, dict):
        code = exc.detail.get('code')
    for candidate in (code, str(exc) if len(str(exc)) < 97 else ''):
        if isinstance(candidate, str) and re.fullmatch(r'[A-Z]+_[A-Z0-9_]{2,90}', candidate):
            code = candidate
            break
    else:
        code = 'EXECUTION_' + type(exc).__name__.upper()
    category = ('database' if isinstance(exc, SQLAlchemyError) else
                'original_storage' if isinstance(exc, OSError) and not isinstance(exc, TimeoutError) else
                'dependency_timeout' if 'timeout' in type(exc).__name__.lower() else
                'input_version' if code in {'EXECUTION_LEASE_EXPIRED', 'INPUT_VERSION_CHANGED'} else 'processing')
    explanations = {'database': '数据库保存或队列操作失败', 'original_storage': '原件或必要结果文件无法读取/保存',
        'dependency_timeout': '外部 OCR/AI 服务响应超时', 'input_version': '输入或执行版本已更新，旧结果未写回',
        'processing': '处理步骤出现错误，请按错误码检查后重试'}
    return dict(code=code, category=category, exception_type=type(exc).__name__, stage=data['stage'],
        exception_chain=chain + [type(exc).__name__],
        execution_id=data['id'], job_id=job.id, attempt=job.attempts,
        message=f"{data['stage']}：{explanations[category]}（{code}）。已保存材料保留。",
        errno=exc.errno if isinstance(exc, OSError) else None,
        sqlstate=getattr(getattr(exc, 'orig', None), 'pgcode', None),
        http_status=exc.status_code if isinstance(exc, HTTPException) else
                    getattr(getattr(exc, 'response', None), 'status_code', None),
        site=[f'{Path(frame.filename).name}:{frame.name}:{frame.lineno}'
              for frame in traceback.extract_tb(exc.__traceback__)[-3:]])


def _job(db, job_id, *, lock=False):
    if db.bind.dialect.name == 'sqlite':
        connector = get_queue_app(db.bind).connector
        job = dict(connector.jobs[job_id])
        heartbeat = connector.workers.get(job['worker_id'])
        job['last_heartbeat'] = heartbeat
        job['recovery_pending'] = job['status'] in {'doing', 'aborting'} and (
            heartbeat is None or heartbeat < datetime.now(timezone.utc) - timedelta(
                seconds=settings.BUSINESS_STALLED_HEARTBEAT_SECONDS))
        return job
    query = '''SELECT j.id, j.status::text, j.attempts, j.worker_id, j.scheduled_at,
        j.abort_requested, w.last_heartbeat,
        (j.status IN ('doing', 'aborting') AND (w.last_heartbeat IS NULL OR
          w.last_heartbeat < now() - make_interval(secs => :heartbeat_seconds))) AS recovery_pending
        FROM procrastinate_jobs j LEFT JOIN procrastinate_workers w ON w.id=j.worker_id
        WHERE j.id=:id'''
    return db.execute(text(query + (' FOR UPDATE OF j' if lock else '')),
        {'id': job_id, 'heartbeat_seconds': settings.BUSINESS_STALLED_HEARTBEAT_SECONDS}).mappings().one()


def accept_execution(db: Session, *, owner_id: int, stage: str, batch_id: str, input_version: str,
                     payload: dict, task_id: int | None = None, execution_id: str | None = None):
    if stage not in {'parse', 'submit', 'review', 'refresh'}:
        raise ValueError('Unsupported execution stage')
    identity = json.dumps([owner_id, stage, batch_id, input_version], separators=(',', ':'))
    key = hashlib.sha256(identity.encode()).hexdigest()
    if db.bind.dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))'), {'key': key})
    old = db.scalar(select(ExecutionRequest).where(ExecutionRequest.idempotency_key == key))
    if old:
        return old
    if execution_id and db.get(ExecutionRequest, execution_id):
        raise ValueError('Execution ID belongs to another immutable input')
    request_id = execution_id or uuid.uuid4().hex
    if len(request_id) != 32 or any(c not in '0123456789abcdef' for c in request_id):
        raise ValueError('Invalid execution ID')
    app = get_queue_app(db.bind)
    job_id = app.configure_task(name=TASK, queue=QUEUE, connection=db.connection(),
        lock=f'hbcn:task:{task_id}' if task_id is not None else f'hbcn:batch:{batch_id}').defer(execution_id=request_id)
    row = ExecutionRequest(id=request_id, owner_id=owner_id, stage=stage, batch_id=batch_id,
        input_version=input_version, idempotency_key=key, job_id=job_id, task_id=task_id, payload=deepcopy(payload))
    db.add(row)
    db.flush()
    return row


def _owned(db, execution_id, owner_id):
    row = db.get(ExecutionRequest, execution_id)
    if row is None or (owner_id is not None and row.owner_id != owner_id):
        raise LookupError('Execution not found')
    return row


def _project(db, row):
    job = _job(db, row.job_id)
    native = job['status']
    recovery_pending = bool(job.get('recovery_pending'))
    state = 'interrupted' if recovery_pending else STATUS[native]
    parse_id = row.id if row.stage == 'parse' else row.payload.get('parse_run_id')
    mapped = db.get(ParsingTaskSubmission, parse_id) if parse_id else None
    task_code = mapped.task.task_code if mapped else None
    if row.task_id and not task_code:
        from ..models import ReviewTask
        task = db.get(ReviewTask, row.task_id)
        task_code = task.task_code if task else None
    return dict(id=row.id, run_id=row.batch_id, owner_id=row.owner_id, state=state,
        created_at=row.created_at.isoformat(), updated_at=row.created_at.isoformat(),
        filenames=deepcopy(row.payload.get('filenames') or []), create_task=bool(row.payload.get('create_task')),
        result=deepcopy(row.result), task_code=task_code,
        error=(row.error or {}).get('code'), error_detail=deepcopy(row.error),
        detail=('后台执行进程已失活，任务和材料保留，等待后台恢复；无需重复上传。'
                if recovery_pending else (row.error or {}).get('message')),
        execution=dict(id=row.id, job_id=row.job_id, stage=row.stage, status=state,
            native_status=native, recovery_pending=recovery_pending,
            last_heartbeat=job.get('last_heartbeat'),
            detail=('后台执行进程已失活，等待后台恢复。' if recovery_pending else (row.error or {}).get('message')),
            attempts=job['attempts'], retryable=native == 'failed',
            scheduled_at=job.get('scheduled_at')))


def get_execution(db: Session, execution_id: str, owner_id: int):
    row = _owned(db, execution_id, owner_id)
    result = _project(db, row)
    if row.stage == 'parse':
        child = db.scalar(select(ExecutionRequest).where(ExecutionRequest.stage == 'submit',
            ExecutionRequest.batch_id == row.batch_id, ExecutionRequest.owner_id == row.owner_id,
            ExecutionRequest.input_version == row.input_version).order_by(ExecutionRequest.created_at.desc()).limit(1))
        if child:
            submission = _project(db, child)
            result.update(task_state=submission['state'], task_execution=submission['execution'],
                task_error=submission.get('detail'), task_error_code=submission.get('error'))
        if result.get('task_code'):
            mapping = db.get(ParsingTaskSubmission, row.id)
            task_id = mapping.task_id if mapping else row.task_id
            review = db.scalar(select(ExecutionRequest).where(ExecutionRequest.task_id == task_id,
                ExecutionRequest.stage.in_(['review', 'refresh'])).order_by(
                    ExecutionRequest.created_at.desc(), ExecutionRequest.id.desc()).limit(1)) if task_id else None
            if review:
                projected = _project(db, review)
                result.update(task_state=projected['state'], task_execution=projected['execution'],
                    task_error=projected.get('detail'), task_error_code=projected.get('error'))
    return result


def list_executions(db: Session, owner_id: int | None = None):
    query = select(ExecutionRequest).order_by(ExecutionRequest.created_at.desc(), ExecutionRequest.id)
    if owner_id is not None:
        query = query.where(ExecutionRequest.owner_id == owner_id)
    return [get_execution(db, row.id, row.owner_id) for row in db.scalars(query).all()]


def retry_execution(db: Session, execution_id: str, owner_id: int):
    row = _owned(db, execution_id, owner_id)
    job = _job(db, row.job_id, lock=True)
    if job['status'] == 'failed':
        if db.bind.dialect.name == 'postgresql':
            db.execute(text('SELECT procrastinate_retry_job_v2(:id, now(), NULL, NULL, NULL)'), {'id': row.job_id})
        else:
            get_queue_app(db.bind).job_manager.retry_job_by_id(row.job_id, datetime.now(timezone.utc))
        row.error = None
    elif job['status'] in {'cancelled', 'aborted'}:
        raise ValueError('Cancelled work requires a new explicitly accepted execution')
    return _project(db, row)


def assert_current_execution(db):
    """Fence stale/aborted worker results using the queue's own attempt identity."""
    lease = current_job.get()
    if lease is None:
        return
    job = _job(db, lease['job_id'], lock=True)
    if (job['status'] != 'doing' or job['worker_id'] != lease['worker_id']
            or job['attempts'] != lease['attempts'] or job.get('abort_requested')
            or job.get('recovery_pending')):
        raise RuntimeError('EXECUTION_LEASE_EXPIRED')


def store_result(db: Session, execution_id: str, result: dict):
    assert_current_execution(db)
    row = _owned(db, execution_id, None)
    row.result, row.error = deepcopy(result), None
    if isinstance(result, dict) and result.get('task_id') is not None:
        row.task_id = result['task_id']
    db.flush()


def complete_execution(db: Session, execution_id: str, result: dict):
    """Persist the actual result and defer its next stage in this transaction."""
    store_result(db, execution_id, result)
    row = _owned(db, execution_id, None)
    if row.stage == 'parse' and row.payload.get('create_task'):
        accept_execution(db, owner_id=row.owner_id, stage='submit', batch_id=row.batch_id,
            input_version=row.input_version, payload={'parse_run_id': row.id, 'parent_execution_id': row.id},
            task_id=row.task_id)


def import_completed_execution(db: Session, *, execution_id: str, owner_id: int, stage: str,
        batch_id: str, input_version: str, payload: dict, result: dict):
    """Explicit one-time adoption of an actual completed receipt; no handler runs."""
    existing = db.get(ExecutionRequest, execution_id)
    if existing:
        if existing.owner_id != owner_id or existing.stage != stage or existing.input_version != input_version:
            raise ValueError('Historical receipt identity mismatch')
        return existing
    row = accept_execution(db, owner_id=owner_id, stage=stage, batch_id=batch_id,
        input_version=input_version, payload=payload, execution_id=execution_id)
    row.result = deepcopy(result)
    if db.bind.dialect.name == 'postgresql':
        db.execute(text("SELECT procrastinate_finish_job_v1(:id, 'succeeded', false)"), {'id': row.job_id})
    else:
        from procrastinate import sql
        app = get_queue_app(db.bind)
        app.connector.execute_query(sql.queries['finish_job'], job_id=row.job_id, status='succeeded', delete_job=False)
    return row


def execute_request(engine, context, execution_id):
    with Session(engine) as db:
        row = _owned(db, execution_id, None)
        data = {name: deepcopy(getattr(row, name)) for name in
                ('id', 'owner_id', 'stage', 'batch_id', 'input_version', 'task_id', 'payload', 'result')}
    token = current_job.set(dict(job_id=context.job.id, worker_id=context.job.worker_id, attempts=context.job.attempts))
    try:
        if context.should_abort():
            raise RuntimeError('EXECUTION_ABORT_REQUESTED')
        result = get_handler(data['stage'])(data)
        with Session(engine) as db, db.begin():
            complete_execution(db, execution_id, result)
        return {'execution_id': execution_id}
    except Exception as exc:
        diagnostic = _diagnostic(exc, data, context.job)
        _LOG.error('execution_failure %s', json.dumps(diagnostic, ensure_ascii=False))
        with Session(engine) as db, db.begin():
            try:
                assert_current_execution(db)
            except RuntimeError:
                pass  # An expired attempt must not overwrite a newer attempt's error.
            else:
                row = _owned(db, execution_id, None)
                row.error = diagnostic
        raise ExecutionFailure(json.dumps(diagnostic, ensure_ascii=False)) from None
    finally:
        current_job.reset(token)
