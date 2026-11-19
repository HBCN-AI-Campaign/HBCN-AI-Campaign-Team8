"""Assistant resource access, durable public events and a single AI run per room.

Database constraints coordinate admission. The worker is local to this API process;
on a process crash expired runs fail explicitly, rather than silently rerunning AI.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from . import models
from .assistant_models import AssistantAudit, AssistantEvent, AssistantMember, AssistantMessageAuthor, AssistantRun
from .assistant_service import task_for_user
from .assistant_contract import ASSISTANT_RUN_EXPIRY_SECONDS, ASSISTANT_RUN_TIMEOUT_SECONDS

log = logging.getLogger(__name__)
workers: dict[str, asyncio.Task] = {}


def session_for_user(db: Session, session_id: int, user: models.User) -> models.AssistantSession:
    db.refresh(user)
    session = db.get(models.AssistantSession, session_id)
    if not user.is_active or user.role not in (models.Role.REVIEWER, models.Role.OPERATOR) or not session:
        raise HTTPException(404, "助手会话不存在或无权访问")
    if session.user_id != user.id:
        member = db.query(AssistantMember).populate_existing().filter_by(session_id=session_id, user_id=user.id).first()
        if not member or user.role != models.Role.REVIEWER:
            raise HTTPException(404, "助手会话不存在或无权访问")
    if session.task_code and not task_for_user(db, user, session.task_code):
        raise HTTPException(404, "任务不存在或无权访问")
    for event in db.query(AssistantEvent).filter_by(session_id=session_id):
        code = event.payload.get('task_code') if event.payload.get('event') == 'task_context' else None
        if code and not task_for_user(db, user, code):
            raise HTTPException(404, "会话涉及的任务不存在或无权访问")
    return session


def is_shared(db: Session, session_id: int) -> bool:
    return db.query(AssistantMember).filter_by(session_id=session_id).first() is not None


def visible_sessions(db: Session, user: models.User):
    joined = db.query(AssistantMember.session_id).filter_by(user_id=user.id)
    rows = db.query(models.AssistantSession).filter(or_(
        models.AssistantSession.user_id == user.id,
        models.AssistantSession.id.in_(joined) if user.role == models.Role.REVIEWER else False,
    )).order_by(models.AssistantSession.updated_at.desc()).all()
    visible = []
    for row in rows:
        try:
            session_for_user(db, row.id, user)
            visible.append(row)
        except HTTPException:
            continue
    return visible


def author_out(db: Session, message: models.AssistantMessage) -> dict:
    identity = db.get(AssistantMessageAuthor, message.id)
    if identity:
        return {"author_id": identity.user_id, "author_name": identity.display_name, "run_id": identity.run_id,
                "task_code": run_task_code(db, identity.run_id, message.session) if identity.run_id else message.session.task_code}
    # Before collaboration existed, every user message belonged to its owner.
    owner = db.get(models.User, message.session.user_id) if message.role == "user" else None
    return {"author_id": owner.id if owner else None, "author_name": owner.display_name if owner else "慧眼助手", "run_id": None, "task_code": message.session.task_code}


def public_event(db: Session, session_id: int, payload: dict, run_id: str | None = None):
    row = AssistantEvent(session_id=session_id, run_id=run_id, payload=payload)
    db.add(row)
    db.flush()
    return row


def commit_run_event(db: Session, run: AssistantRun, payload: dict):
    """Commit the final message, events and terminal run as one DB transaction.

    stream_assistant leaves its final message pending for this caller. Neither
    history readers nor event/result readers may observe a partial completion.
    """
    public_event(db, run.session_id, payload, run.id)
    if payload.get('event') == 'message_end':
        run.status = 'error' if payload.get('incomplete') else 'completed'
        run.active_session_id = None
        public_event(db, run.session_id, {'event': 'run_end', 'status': run.status}, run.id)
    db.commit()


def expire_runs(db: Session, session_id: int):
    rows = db.query(AssistantRun).filter(
        AssistantRun.active_session_id == session_id, AssistantRun.expires_at < datetime.now(timezone.utc)
    ).all()
    for run in rows:
        retain_unfinished_answer(db, run, "本轮未完成；已保存取得的内容与来源，可继续提问。")
        run.status = "error"
        run.active_session_id = None
        public_event(db, session_id, {"event": "error", "message": "本轮未完成；已保存取得的内容与来源，可继续提问。"}, run.id)
        public_event(db, session_id, {"event": "run_end", "status": "error"}, run.id)
    if rows:
        db.commit()


def selected_task_code(db, user, session, payload):
    code = payload.task_code or session.task_code
    if code != session.task_code and is_shared(db, session.id):
        raise HTTPException(409, "共享会话保持当前任务；请在个人会话跨任务分析")
    if code and not task_for_user(db, user, code):
        raise HTTPException(404, "任务不存在或无权访问")
    return code


def run_task_code(db, run_id, session):
    row = db.query(AssistantEvent).filter_by(session_id=session.id, run_id=run_id).order_by(AssistantEvent.id).all()
    context = next((item.payload for item in row if item.payload.get('event') == 'task_context'), None)
    return context.get('task_code') if context is not None else session.task_code


def admit_run(db: Session, user: models.User, session: models.AssistantSession, payload) -> tuple[AssistantRun, bool]:
    task_code = selected_task_code(db, user, session, payload)
    expire_runs(db, session.id)
    client_id = payload.client_message_id or str(uuid4())
    digest = hashlib.sha256(json.dumps({
        "content": payload.content, "task_code": task_code, "skill_id": payload.skill_id,
        "source_policy": payload.source_policy, "knowledge_scope": payload.knowledge_scope,
    }, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    existing = db.query(AssistantRun).filter_by(session_id=session.id, user_id=user.id, client_message_id=client_id).first()
    if existing:
        if existing.request_hash != digest:
            raise HTTPException(409, "同一请求标识不能用于不同消息")
        return existing, False
    active = db.query(AssistantRun).filter_by(active_session_id=session.id).first()
    if active:
        # Another transaction may admit this same request between our first
        # lookup and the active-slot query. It is a retry, not a busy conflict.
        if (active.user_id == user.id and active.client_message_id == client_id
                and active.request_hash == digest):
            return active, False
        raise HTTPException(409, "当前会话的 AI 正在工作；可继续发送讨论消息，稍后再提问")
    run = AssistantRun(
        id=str(uuid4()), session_id=session.id, user_id=user.id, client_message_id=client_id,
        request_hash=digest, active_session_id=session.id, status="running",
        # Expiry allows only persistence/cleanup margin beyond the turn deadline.
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=ASSISTANT_RUN_EXPIRY_SECONDS),
    )
    db.add(run)
    try:
        db.flush()
        public_event(db, session.id, {"event": "task_context", "task_code": task_code}, run.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.query(AssistantRun).filter_by(session_id=session.id, user_id=user.id, client_message_id=client_id).first()
        if existing and existing.request_hash == digest:
            return existing, False
        raise HTTPException(409, "当前会话已有运行，请刷新后重试")
    db.refresh(run)
    return run, True


def run_remaining_seconds(run: AssistantRun) -> float:
    created = run.created_at.replace(tzinfo=timezone.utc) if run.created_at.tzinfo is None else run.created_at
    return max(0.0, ASSISTANT_RUN_TIMEOUT_SECONDS - (datetime.now(timezone.utc) - created).total_seconds())


def run_out(run: AssistantRun) -> dict:
    created = run.created_at.replace(tzinfo=timezone.utc) if run.created_at.tzinfo is None else run.created_at.astimezone(timezone.utc)
    return {"id": run.id, "status": run.status, "session_id": run.session_id, "user_id": run.user_id,
            "client_message_id": run.client_message_id,
            "created_at": created,
            "deadline_at": created + timedelta(seconds=ASSISTANT_RUN_TIMEOUT_SECONDS),
            "run_timeout_seconds": ASSISTANT_RUN_TIMEOUT_SECONDS}


async def execute_run(factory, run_id: str, content: str, skill_id: str | None,
                      source_policy: str = 'auto', knowledge_scope: str = 'all'):
    from .assistant_service import stream_assistant
    terminal = "error"
    failed = False
    with factory() as db:
        try:
            loaded = await run_in_threadpool(_load_run, db, run_id)
            if loaded is None:
                return
            run, user, session = loaded
            # wait_for bounds both model access and retrieval; no immortal room lock.
            async with asyncio.timeout(run_remaining_seconds(run)):
                async for event in stream_assistant(db, user, session, content, run_task_code(db, run.id, session), skill_id,
                                                   run_id=run.id, source_policy=source_policy, knowledge_scope=knowledge_scope):
                    status = await run_in_threadpool(_save_run_event, db, run, user, session, event)
                    if status != "running":
                        terminal = status
                        break
        except asyncio.CancelledError:
            terminal = "cancelled"
        except TimeoutError:
            failed = "本轮未完成；已保存取得的内容与来源，可继续提问。"
        except Exception:
            failed = True
            log.exception("Assistant collaboration run failed")
        finally:
            await run_in_threadpool(_finish_run, db, run_id, terminal, failed)


def _load_run(db, run_id):
    run = db.get(AssistantRun, run_id)
    if not run or run.status != "running":
        db.rollback()
        return None
    user = db.get(models.User, run.user_id)
    session = session_for_user(db, run.session_id, user)
    # Worker sessions use expire_on_commit=False. Release the read transaction
    # before handing control to asynchronous retrieval/model work.
    db.commit()
    return run, user, session


def _save_run_event(db, run, user, session, event):
    db.refresh(run)
    if run.status != "running":
        status = run.status
        db.rollback()
        return status
    session_for_user(db, session.id, user)
    commit_run_event(db, run, event)
    return run.status


def retain_unfinished_answer(db, run, notice):
    """Preserve committed public checkpoints, never tool logs or reasoning."""
    message = db.query(models.AssistantMessage).join(AssistantMessageAuthor,
        AssistantMessageAuthor.message_id == models.AssistantMessage.id).filter(
        AssistantMessageAuthor.run_id == run.id, models.AssistantMessage.role == 'assistant').first()
    if message is None:
        message = models.AssistantMessage(session_id=run.session_id, role='assistant',
            content='本轮未完成，尚未取得可展示的结论或来源。可继续提问。', status='partial', steps=[], citations=[])
        db.add(message)
        db.flush()
        db.add(AssistantMessageAuthor(message_id=message.id, display_name='慧眼助手', run_id=run.id))
    else:
        if notice not in message.content:
            message.content += '\n\n' + notice
        message.status = 'partial'
    db.flush()
    from .assistant_schemas import AssistantMessageOut
    public_event(db, run.session_id, {'event': 'checkpoint', 'incomplete': True,
        'message': AssistantMessageOut.model_validate(message).model_copy(update={
            'author_name': '慧眼助手', 'run_id': run.id}).model_dump(mode='json')}, run.id)


def _finish_run(db, run_id, terminal, failed=False):
    # Also rolls back an answer if cancellation/failure interrupted its atomic
    # completion. No transaction is carried across an external await.
    db.rollback()
    run = db.get(AssistantRun, run_id)
    if run and run.active_session_id is not None:
        if run.status != "running":
            terminal = run.status
        retain_unfinished_answer(db, run, "本轮已停止，已保存取得的内容与来源。" if terminal == "cancelled" else "本轮未完成；已保存取得的内容与来源，可继续提问。")
        run.status = terminal
        run.active_session_id = None
        if failed:
            public_event(db, run.session_id, {"event": "error", "message": failed if isinstance(failed, str) else "本轮未完成；已保存取得的内容与来源，可继续提问。"}, run.id)
        public_event(db, run.session_id, {"event": "run_end", "status": terminal}, run.id)
        db.commit()
    else:
        db.rollback()


def launch_run(db: Session, run: AssistantRun, content: str, skill_id: str | None,
               source_policy: str = 'auto', knowledge_scope: str = 'all'):
    # New sessions per worker: never retain the HTTP dependency's DB session.
    factory = sessionmaker(bind=db.get_bind(), expire_on_commit=False)
    run_id = run if isinstance(run, str) else run.id
    task = asyncio.create_task(execute_run(factory, run_id, content, skill_id, source_policy, knowledge_scope))
    workers[run_id] = task
    def finished(done):
        workers.pop(run_id, None)
        # Cancellation may happen before the coroutine starts, so its finally
        # block is not guaranteed to run. Release the persisted slot here too.
        error = None if done.cancelled() else done.exception()
        if done.cancelled() or error:
            async def cleanup():
                def release():
                    with factory() as cleanup_db:
                        _finish_run(cleanup_db, run_id, "cancelled" if done.cancelled() else "error")
                try:
                    await run_in_threadpool(release)
                except Exception:
                    log.exception("Assistant worker cleanup failed; persisted run will expire")
            asyncio.create_task(cleanup())
        if error:
            log.error("Assistant worker exited unexpectedly; the persisted run will expire", exc_info=error)
    task.add_done_callback(finished)


def add_discussion(db: Session, session: models.AssistantSession, user: models.User, content: str):
    message = models.AssistantMessage(session_id=session.id, role="user", content=content)
    db.add(message)
    db.flush()
    db.add(AssistantMessageAuthor(message_id=message.id, user_id=user.id, display_name=user.display_name))
    session.updated_at = datetime.now(timezone.utc)
    db.flush()
    return message
