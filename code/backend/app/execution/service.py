"""Transaction-bound acceptance and read-only projections of native queue facts."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import re
import traceback
import uuid

from sqlalchemy import bindparam, select, text
from sqlalchemy.exc import NoResultFound
from sqlalchemy.orm import Session

from ..config import settings
from ..models import ExecutionRequest, ParsingTaskSubmission, ReviewTask, TaskStatus
from .queue import QUEUE, TASK, get_queue_app
from .registry import current_job, get_handler

STATUS = {'todo': 'queued', 'doing': 'running', 'succeeded': 'completed', 'failed': 'failed',
          'cancelled': 'interrupted', 'aborted': 'interrupted', 'aborting': 'running'}
_LOG = logging.getLogger(__name__)
_SUMMARY_COLUMNS = (ExecutionRequest.id, ExecutionRequest.owner_id, ExecutionRequest.stage,
    ExecutionRequest.batch_id, ExecutionRequest.input_version, ExecutionRequest.job_id,
    ExecutionRequest.task_id, ExecutionRequest.payload, ExecutionRequest.error,
    ExecutionRequest.created_at)
_PROGRESS_COLUMN = ExecutionRequest.result['progress'].label('progress')
_QUEUE_JOB_SELECT = '''SELECT j.id, j.status::text, j.attempts, j.worker_id, j.scheduled_at,
    j.abort_requested, w.last_heartbeat,
    (j.status IN ('doing', 'aborting') AND (w.last_heartbeat IS NULL OR
      w.last_heartbeat < now() - make_interval(secs => :heartbeat_seconds))) AS recovery_pending
    FROM procrastinate_jobs j LEFT JOIN procrastinate_workers w ON w.id=j.worker_id'''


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
    message=f"{data['stage']}：{explanations[category]}（{code}）。已保存材料保留。"
    if code=='DOCUMENT_TYPE_UNRESOLVED' and isinstance(exc,HTTPException) and isinstance(exc.detail,dict):
        names=exc.detail.get('filenames') or []
        names=[Path(str(name).replace('\\','/')).name[:200] for name in names[:50]]
        category='document_type'
        message=('以下文件的类别尚未识别：'+ '、'.join(names)+
            '。请核实原件，重新上传时可选择文件类别；已保存材料和成功解析缓存保留。')
    return dict(code=code, category=category, exception_type=type(exc).__name__, stage=data['stage'],
        exception_chain=chain + [type(exc).__name__],
        execution_id=data['id'], job_id=job.id, attempt=job.attempts,
        message=message,
        errno=exc.errno if isinstance(exc, OSError) else None,
        sqlstate=getattr(getattr(exc, 'orig', None), 'pgcode', None),
        http_status=exc.status_code if isinstance(exc, HTTPException) else
                    getattr(getattr(exc, 'response', None), 'status_code', None),
        site=[f'{Path(frame.filename).name}:{frame.name}:{frame.lineno}'
              for frame in traceback.extract_tb(exc.__traceback__)[-3:]])


def _job(db, job_id, *, lock=False):
    if db.bind.dialect.name == 'sqlite':
        return _memory_job(get_queue_app(db.bind).connector, job_id)
    query = _QUEUE_JOB_SELECT + ' WHERE j.id=:id' + (' FOR UPDATE OF j' if lock else '')
    return db.execute(text(query),
        {'id': job_id, 'heartbeat_seconds': settings.BUSINESS_STALLED_HEARTBEAT_SECONDS}).mappings().one()


def _memory_job(connector, job_id):
    job = dict(connector.jobs[job_id])
    heartbeat = connector.workers.get(job['worker_id'])
    job['last_heartbeat'] = heartbeat
    job['recovery_pending'] = job['status'] in {'doing', 'aborting'} and (
        heartbeat is None or heartbeat < datetime.now(timezone.utc) - timedelta(
            seconds=settings.BUSINESS_STALLED_HEARTBEAT_SECONDS))
    return job


def _jobs(db, job_ids):
    """One native-queue read for a list; missing jobs remain visible as errors."""
    ids = sorted(set(job_ids))
    if not ids:
        return {}
    if db.bind.dialect.name == 'sqlite':
        connector = get_queue_app(db.bind).connector
        return {job_id: _memory_job(connector, job_id) for job_id in ids}
    query = text(_QUEUE_JOB_SELECT + ' WHERE j.id IN :ids').bindparams(
        bindparam('ids', expanding=True))
    found = {job['id']: job for job in db.execute(query, {'ids': ids,
        'heartbeat_seconds': settings.BUSINESS_STALLED_HEARTBEAT_SECONDS}).mappings()}
    if len(found) != len(ids):
        raise NoResultFound('Accepted execution is missing its native queue job')
    return found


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
    parse_id = row.id if row.stage == 'parse' else row.payload.get('parse_run_id')
    mapped = db.get(ParsingTaskSubmission, parse_id) if parse_id else None
    task_code = mapped.task.task_code if mapped else None
    if row.task_id and not task_code:
        task = db.get(ReviewTask, row.task_id)
        task_code = task.task_code if task else None
    return _project_facts(row, job, task_code, full=True)


def _project_facts(row, job, task_code, *, full=False):
    """Use the same queue-state and error presentation for list and detail."""
    native = job['status']
    recovery_pending = bool(job.get('recovery_pending'))
    state = 'interrupted' if recovery_pending else STATUS[native]
    result = dict(id=row.id, run_id=row.batch_id, owner_id=row.owner_id, state=state,
        created_at=row.created_at.isoformat(), updated_at=row.created_at.isoformat(),
        filenames=deepcopy(row.payload.get('filenames') or []), create_task=bool(row.payload.get('create_task')),
        task_code=task_code,
        error=(row.error or {}).get('code'), error_detail=deepcopy(row.error),
        detail=('后台执行进程已失活，任务和材料保留，等待后台恢复；无需重复上传。'
                if recovery_pending else (row.error or {}).get('message')),
        execution=dict(id=row.id, job_id=row.job_id, stage=row.stage, status=state,
            native_status=native, recovery_pending=recovery_pending,
            last_heartbeat=job.get('last_heartbeat'),
            detail=('后台执行进程已失活，等待后台恢复。' if recovery_pending else (row.error or {}).get('message')),
            attempts=job['attempts'], retryable=native == 'failed',
            scheduled_at=job.get('scheduled_at')))
    progress = getattr(row, 'progress', None)
    if progress is None and isinstance(row, ExecutionRequest):
        progress = (row.result or {}).get('progress')
    if isinstance(progress, dict):
        result['execution']['progress'] = deepcopy(progress)
    if full:
        result['result'] = deepcopy(row.result)
    return result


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


def list_executions(db: Session, owner_id: int | None = None, *, stage: str | None = None):
    """Project summaries in fixed-size query groups without loading result JSON."""
    query = select(*_SUMMARY_COLUMNS, _PROGRESS_COLUMN).order_by(ExecutionRequest.created_at.desc(), ExecutionRequest.id)
    if owner_id is not None:
        query = query.where(ExecutionRequest.owner_id == owner_id)
    if stage is not None:
        query = query.where(ExecutionRequest.stage == stage)
    rows = db.execute(query).all()
    if not rows:
        return []

    parse_rows = [row for row in rows if row.stage == 'parse']
    parse_ids = {row.id if row.stage == 'parse' else row.payload.get('parse_run_id')
                 for row in rows}
    parse_ids.discard(None)
    mappings = dict(db.execute(select(ParsingTaskSubmission.run_id, ParsingTaskSubmission.task_id)
        .where(ParsingTaskSubmission.run_id.in_(parse_ids))).all()) if parse_ids else {}
    task_ids = {row.task_id for row in rows if row.task_id}
    task_ids.update(mappings.values())
    task_codes = dict(db.execute(select(ReviewTask.id, ReviewTask.task_code)
        .where(ReviewTask.id.in_(task_ids))).all()) if task_ids else {}

    children = {}
    if parse_rows:
        keys = {(row.owner_id, row.batch_id, row.input_version) for row in parse_rows}
        child_rows = db.execute(select(*_SUMMARY_COLUMNS, _PROGRESS_COLUMN).where(ExecutionRequest.stage == 'submit',
            ExecutionRequest.batch_id.in_({row.batch_id for row in parse_rows}),
            ExecutionRequest.owner_id.in_({row.owner_id for row in parse_rows}))
            .order_by(ExecutionRequest.created_at.desc(), ExecutionRequest.id.desc())).all()
        for child in child_rows:
            key = (child.owner_id, child.batch_id, child.input_version)
            if key in keys:
                children.setdefault(key, child)

    review_ids = {mappings.get(row.id) or row.task_id for row in parse_rows
                  if task_codes.get(mappings.get(row.id) or row.task_id)}
    reviews = {}
    if review_ids:
        review_rows = db.execute(select(*_SUMMARY_COLUMNS, _PROGRESS_COLUMN).where(
            ExecutionRequest.task_id.in_(review_ids),
            ExecutionRequest.stage.in_(['review', 'refresh']))
            .order_by(ExecutionRequest.created_at.desc(), ExecutionRequest.id.desc())).all()
        for review in review_rows:
            reviews.setdefault(review.task_id, review)

    jobs = _jobs(db, [row.job_id for row in rows] +
        [row.job_id for row in children.values()] + [row.job_id for row in reviews.values()])
    summaries = []
    for row in rows:
        parse_id = row.id if row.stage == 'parse' else row.payload.get('parse_run_id')
        task_id = mappings.get(parse_id) or row.task_id
        shown = _project_facts(row, jobs[row.job_id], task_codes.get(task_id))
        if row.stage == 'parse':
            child = children.get((row.owner_id, row.batch_id, row.input_version))
            if child:
                projected = _project_facts(child, jobs[child.job_id], task_codes.get(child.task_id))
                shown.update(task_state=projected['state'], task_execution=projected['execution'],
                    task_error=projected.get('detail'), task_error_code=projected.get('error'))
            review = reviews.get(task_id) if shown.get('task_code') else None
            if review:
                projected = _project_facts(review, jobs[review.job_id], task_codes.get(task_id))
                shown.update(task_state=projected['state'], task_execution=projected['execution'],
                    task_error=projected.get('detail'), task_error_code=projected.get('error'))
        summaries.append(shown)
    return summaries


def retry_execution(db: Session, execution_id: str, owner_id: int):
    row = _owned(db, execution_id, owner_id)
    if row.task_id:
        from ..task_visibility import is_deleted
        task = db.get(ReviewTask, row.task_id)
        if task is not None and is_deleted(task):
            raise ValueError('任务已删除，不能重新执行')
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


def _restore_failed_checker_recheck(task, payload):
    """Return a failed assigned-guarantee recheck to its existing review state."""
    from ..business_review.review_configuration import is_guarantee
    if (payload.get('checker_recheck') is True
            and task is not None
            and task.status == TaskStatus.AI_REVIEWING
            and task.assigned_reviewer_id == payload.get('actor_id')
            and is_guarantee(task)):
        task.status = TaskStatus.TO_RECHECK
        return True
    return False


def execute_request(engine, context, execution_id):
    with Session(engine) as db:
        row = _owned(db, execution_id, None)
        data = {name: deepcopy(getattr(row, name)) for name in
                ('id', 'owner_id', 'stage', 'batch_id', 'input_version', 'task_id', 'payload', 'result')}
    token = current_job.set(dict(job_id=context.job.id, worker_id=context.job.worker_id, attempts=context.job.attempts))
    from .progress import ProgressRecorder, _reporter, report_progress
    progress_token = _reporter.set(ProgressRecorder(engine, execution_id))
    try:
        if context.should_abort():
            raise RuntimeError('EXECUTION_ABORT_REQUESTED')
        report_progress('preparing', {'parse': '正在准备材料识别', 'submit': '正在保存解析结果',
            'review': '正在读取审核材料与规则', 'refresh': '正在准备更新识别字段'}[data['stage']])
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
                task = db.get(ReviewTask, row.task_id) if row.task_id is not None else None
                _restore_failed_checker_recheck(task, row.payload or {})
        raise ExecutionFailure(json.dumps(diagnostic, ensure_ascii=False)) from None
    finally:
        _reporter.reset(progress_token)
        current_job.reset(token)
