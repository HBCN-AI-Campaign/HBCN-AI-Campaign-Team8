"""Continue an accepted upload on the existing parser worker, without browser state."""
import json
import re
import threading

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from ..database import SessionLocal
from ..models import ParsingTaskSubmission, Role, User
from ..schemas import TaskCreate
from . import jobs

_LOCK = threading.RLock()
_ACTIVE = set()


def finish_task(run):
    """The lock protects scheduling only; database/AI work never holds it."""
    run_id = run['id']
    with _LOCK:
        if run_id in _ACTIVE:
            return
        current = jobs.read_run(run_id, run['owner_id'])
        run.clear()
        run.update(current)
        if run.get('task_code'):
            return
        _ACTIVE.add(run_id)
        run.update(task_state='running', task_process=jobs._PROCESS, updated_at=jobs.now())
        jobs._write(run)
    try:
        with SessionLocal() as db:
            existing = db.get(ParsingTaskSubmission, run_id)
            if existing:
                run.update(task_code=existing.task.task_code, task_state='completed', task_error=None, task_error_code=None)
                return
            result = run['result']
            amount = result.get('suggested_amount')
            amount = str(amount).strip() if amount is not None else ''
            payload = TaskCreate(
                submission_run_id=run['id'],
                customer_no=result.get('suggested_customer_no'),
                borrower=result.get('suggested_borrower') or '',
                drawdown_currency=result.get('suggested_currency') or '',
                drawdown_amount=amount if re.fullmatch(r'\d+(?:\.\d+)?', amount) else None,
                documents=[dict(parse_run_id=run['id'], doc_code=d['doc_code'],
                    type_code=d['type_code'], pdf_file=d.get('pdf_file'),
                    fields={f['key']: f.get('value') for f in d.get('fields', [])})
                    for d in result.get('documents', [])],
            )
            if not payload.documents:
                raise ValueError('EMPTY_PARSE_RESULT')
            user = db.get(User, run['owner_id'])
            if not user or not user.is_active or user.role != Role.OPERATOR:
                raise ValueError('SUBMITTER_UNAVAILABLE')
            from ..routers.tasks import create_task
            try:
                task = create_task(payload, db=db, user=user)
            except IntegrityError:
                db.rollback()
                existing = db.get(ParsingTaskSubmission, run['id'])
                if not existing:
                    raise
                task = existing.task
            run.update(task_code=task.task_code, task_state='completed', task_error=None, task_error_code=None)
    except Exception as exc:
        detail = exc.detail if isinstance(exc, HTTPException) else None
        if isinstance(detail, dict):
            detail = detail.get('message')
        run.update(task_state='failed', task_error_code=type(exc).__name__, task_error=detail if isinstance(detail, str) else
            '任务保存或首次初审未完成；解析结果已保留，可继续保存，无需重新上传。')
    finally:
        with _LOCK:
            run['updated_at'] = jobs.now()
            jobs._write(run)
            _ACTIVE.discard(run_id)


def _finish_queued_task(run):
    try:
        finish_task(run)
    finally:
        jobs._CAPACITY.release()


def request_task(run_id, owner_id):
    """Retry only the save/review stage; never upload or parse the materials again."""
    with _LOCK:
        run = jobs.read_run(run_id, owner_id)
        if run.get('task_code'):
            return run
        if run['state'] != 'completed':
            raise ValueError('材料尚未完成解析，请查看当前处理进度')
        if run.get('task_state') in {'queued', 'running'} and run.get('task_process') == jobs._PROCESS:
            return run
        if not jobs._CAPACITY.acquire(blocking=False):
            raise HTTPException(429, '处理队列已满，请稍后继续保存；现有解析结果已保留')
        run.update(create_task=True, task_state='queued', task_process=jobs._PROCESS,
                   task_error=None, task_error_code=None, updated_at=jobs.now())
        try:
            jobs._write(run)
            jobs._WORKER.submit(_finish_queued_task, run)
        except Exception:
            jobs._CAPACITY.release()
            run.update(task_state='failed', task_error='保存队列暂不可用，请稍后继续；解析结果已保留。')
            jobs._write(run)
            raise HTTPException(503, run['task_error']) from None
        return run


def list_runs(user, db):
    from ..models import Document, ReviewTask
    linked = {}
    query = db.query(Document, ReviewTask.task_code).join(ReviewTask)
    if user.role == Role.OPERATOR:
        query = query.filter(ReviewTask.submitted_by == user.id)
    for document, code in query:
        linked[(document.fields or {}).get('_parsing', {}).get('run_id')] = code
    rows = []
    for path in jobs.data_dir().glob('*.json'):
        try:
            receipt = json.loads(path.read_text(encoding='utf-8'))
            if user.role == Role.OPERATOR and receipt['owner_id'] != user.id:
                continue
            run = jobs.read_run(path.stem, receipt['owner_id'])
            task_code = run.get('task_code') or linked.get(run['id'])
            if run.get('create_task') is False and not task_code:
                continue  # Explicit standalone parsing is not a submitted review task.
            if user.role == Role.REVIEWER and not (run.get('create_task') or task_code):
                continue  # Standalone parsing/supplement drafts remain owner-only.
            task_state = run.get('task_state')
            if task_code:
                task_state = 'completed'
            rows.append(dict(id=run['id'], state=run['state'], task_state=task_state,
                task_code=task_code, create_task=bool(run.get('create_task')),
                filenames=run.get('filenames') or [d.get('source_filename', '')
                    for d in (run.get('result') or {}).get('documents', [])],
                created_at=run.get('created_at'), updated_at=run.get('updated_at'),
                progress=run.get('progress'), detail=run.get('task_error') or run.get('detail') or run.get('error')))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return sorted(rows, key=lambda row: row['created_at'] or '', reverse=True)
