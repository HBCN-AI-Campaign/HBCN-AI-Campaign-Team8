"""Resource-scoped collaboration endpoints; no alternate authentication stack."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from .. import models
from ..assistant_collaboration import (
    add_discussion, admit_run, author_out, expire_runs, launch_run, public_event,
    run_out, session_for_user, workers,
)
from ..assistant_models import AssistantAudit, AssistantCustomSkill, AssistantEvent, AssistantExpertProfile, AssistantMember, AssistantRun, AssistantUserSkill
from ..assistant_schemas import (AssistantChatIn, AssistantMessageOut, AssistantRunOut,
    AssistantEventPage, AssistantExpertOut, AssistantMemberOut, AssistantLibrarySkillOut,
    AssistantCustomSkillIn, AssistantCustomSkillUpdate, AssistantCustomSkillDetail,
    AssistantCustomSkillOut, AssistantSkillDetail, AssistantSkillExport)
from ..assistant_service import task_for_user
from ..assistant_skills import (custom_skill_document, get_skill_for_user,
    list_skills, list_user_skills, new_custom_skill_id, skill_content_hash, export_skill_document)
from ..database import get_db
from ..security import get_current_user, require_role

router = APIRouter()
assistant_user = Depends(require_role(models.Role.REVIEWER, models.Role.OPERATOR))


@router.get("/skill-library", response_model=list[AssistantLibrarySkillOut], dependencies=[assistant_user])
def skill_library(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    from ..assistant_skill_publications import list_public_skills
    installed = {row.skill_id: row for row in db.query(AssistantUserSkill).filter_by(user_id=user.id)}
    result = []
    for skill in list_skills():
        digest = skill_content_hash(skill)
        saved = installed.get(skill['id'])
        result.append({**{key: value for key, value in skill.items() if key != 'instructions'},
                       "source": "项目审核目录 · 随版本发布", "installed": saved is not None,
                       "update_available": bool(saved and (saved.version != skill['version'] or saved.content_hash != digest)),
                       "is_custom": False, "editable": False})
    for skill in list_user_skills(db, user.id):
        saved = installed.get(skill['id'])
        result.append({key: value for key, value in skill.items() if key != 'instructions'} | {
            "source": "个人技能 · 仅自己可见", "installed": saved is not None,
            "update_available": bool(saved and (saved.version != skill['version'] or saved.content_hash != skill_content_hash(skill))),
            "is_custom": True, "editable": True,
        })
    for skill in list_public_skills(db):
        saved = installed.get(skill['id'])
        result.append({key: value for key, value in skill.items() if key != 'instructions'} | {
            'source': '经Checker审批 · 公共技能', 'installed': saved is not None,
            'update_available': False,
        })
    return result


@router.post("/skill-library/custom", response_model=AssistantCustomSkillOut, status_code=201, dependencies=[assistant_user])
def create_custom_skill(payload: AssistantCustomSkillIn, db: Session = Depends(get_db),
                        user: models.User = Depends(get_current_user)):
    skill_id = new_custom_skill_id(user.id)
    row = AssistantCustomSkill(
        id=skill_id, user_id=user.id,
        document=custom_skill_document(skill_id, payload.name, payload.desc, payload.instructions, 1),
        revision=1,
    )
    db.add(row)
    db.commit()
    return get_skill_for_user(db, user.id, skill_id)


@router.get("/skill-library/custom/{skill_id}", response_model=AssistantCustomSkillDetail, dependencies=[assistant_user])
def custom_skill_detail(skill_id: str, db: Session = Depends(get_db),
                        user: models.User = Depends(get_current_user)):
    skill = get_skill_for_user(db, user.id, skill_id)
    if not skill or not skill.get("is_custom"):
        raise HTTPException(404, "个人技能不存在")
    return skill


@router.put("/skill-library/custom/{skill_id}", response_model=AssistantCustomSkillOut, dependencies=[assistant_user])
def update_custom_skill(skill_id: str, payload: AssistantCustomSkillUpdate, db: Session = Depends(get_db),
                        user: models.User = Depends(get_current_user)):
    row = db.get(AssistantCustomSkill, skill_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "个人技能不存在")
    if row.revision != payload.expected_revision:
        raise HTTPException(409, "此技能已被其他操作更新，请刷新后重试")
    updated = db.query(AssistantCustomSkill).filter_by(
        id=skill_id, user_id=user.id, revision=payload.expected_revision
    ).update({
        "document": custom_skill_document(skill_id, payload.name, payload.desc, payload.instructions, row.revision + 1),
        "revision": row.revision + 1,
        "updated_at": datetime.now(timezone.utc),
    }, synchronize_session=False)
    if not updated:
        db.rollback()
        raise HTTPException(409, "此技能已被其他操作更新，请刷新后重试")
    db.commit()
    db.expire(row)
    return get_skill_for_user(db, user.id, skill_id)


@router.delete("/skill-library/custom/{skill_id}", dependencies=[assistant_user])
def delete_custom_skill(skill_id: str, expected_revision: int = Query(ge=1), db: Session = Depends(get_db),
                        user: models.User = Depends(get_current_user)):
    row = db.get(AssistantCustomSkill, skill_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "个人技能不存在")
    deleted = db.query(AssistantCustomSkill).filter_by(
        id=skill_id, user_id=user.id, revision=expected_revision,
    ).delete(synchronize_session=False)
    if not deleted:
        db.rollback()
        raise HTTPException(409, "此技能已被其他操作更新，请刷新后再删除")
    db.query(AssistantUserSkill).filter_by(user_id=user.id, skill_id=skill_id).delete(synchronize_session=False)
    db.commit()
    return {"deleted": True}


@router.get("/skill-library/{skill_id}/export", response_model=AssistantSkillExport, dependencies=[assistant_user])
def export_skill(skill_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    skill = get_skill_for_user(db, user.id, skill_id)
    if not skill:
        raise HTTPException(404, "技能不存在或无权访问")
    return {"filename": f"{skill_id}/SKILL.md", "content": export_skill_document(skill)}


@router.get("/skill-library/{skill_id}", response_model=AssistantSkillDetail, dependencies=[assistant_user])
def skill_detail(skill_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    skill = get_skill_for_user(db, user.id, skill_id)
    if not skill:
        raise HTTPException(404, "技能不存在或无权访问")
    return skill


@router.put("/skill-library/{skill_id}", dependencies=[assistant_user])
def install_skill(skill_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    skill = get_skill_for_user(db, user.id, skill_id)
    if not skill:
        raise HTTPException(404, "技能不存在或未通过项目发布审核")
    saved = db.get(AssistantUserSkill, (user.id, skill_id)) or AssistantUserSkill(user_id=user.id, skill_id=skill_id)
    saved.version = skill['version']
    saved.content_hash = skill_content_hash(skill)
    db.add(saved); db.commit()
    return {"installed": True, "version": saved.version}


@router.delete("/skill-library/{skill_id}", dependencies=[assistant_user])
def uninstall_skill(skill_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    saved = db.get(AssistantUserSkill, (user.id, skill_id))
    if saved:
        db.delete(saved); db.commit()
    return {"installed": False}


def owner_session(db, user, session_id):
    session = session_for_user(db, session_id, user)
    if session.user_id != user.id:
        raise HTTPException(403, "仅会话创建者可管理成员")
    return session


class MemberIn(BaseModel):
    user_id: int = Field(gt=0)


class ProfileIn(BaseModel):
    specialty: str = Field(default="", max_length=128)
    bio: str = Field(default="", max_length=1000)
    tags: list[str] = Field(default_factory=list, max_length=8)


@router.get("/experts/me", response_model=ProfileIn)
def my_profile(db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    if user.role != models.Role.REVIEWER:
        raise HTTPException(403, "专家目录仅面向审核人员")
    row = db.get(AssistantExpertProfile, user.id)
    return {"specialty": row.specialty, "bio": row.bio, "tags": row.tags} if row else ProfileIn()


@router.put("/experts/me")
def update_profile(payload: ProfileIn, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    if user.role != models.Role.REVIEWER:
        raise HTTPException(403, "专家目录仅面向审核人员")
    row = db.get(AssistantExpertProfile, user.id) or AssistantExpertProfile(user_id=user.id)
    row.specialty = payload.specialty.strip()
    row.bio = payload.bio.strip()
    row.tags = list(dict.fromkeys(tag.strip()[:40] for tag in payload.tags if tag.strip()))
    db.add(row)
    db.commit()
    return {"saved": True}


@router.get("/experts", response_model=list[AssistantExpertOut])
def experts(session_id: int | None = None, q: str = Query(default="", max_length=128),
            db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    session = session_for_user(db, session_id, user) if session_id else None
    candidates = db.query(models.User, AssistantExpertProfile).outerjoin(
        AssistantExpertProfile, models.User.id == AssistantExpertProfile.user_id
    ).filter(models.User.is_active.is_(True), models.User.role == models.Role.REVIEWER).order_by(models.User.id).all()
    result = []
    needle = q.strip().casefold()
    for target, profile in candidates:
        if session and session.task_code and not task_for_user(db, target, session.task_code):
            continue
        tags = profile.tags if profile else []
        specialty = profile.specialty if profile else ""
        bio = profile.bio if profile else ""
        searchable = " ".join([target.display_name, specialty, bio, *tags]).casefold()
        if needle and needle not in searchable:
            continue
        joined = bool(session and (target.id == session.user_id or db.get(AssistantMember, (session.id, target.id))))
        result.append({"user_id": target.id, "name": target.display_name, "specialty": specialty,
                       "bio": bio, "tags": tags, "profile_source": "本人维护" if profile else "未填写专业资料",
                       "joined": joined, "is_self": target.id == user.id})
        if len(result) >= 50:
            break
    return result


@router.get("/sessions/{session_id}/members", response_model=list[AssistantMemberOut])
def members(session_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    session = session_for_user(db, session_id, user)
    ids = [session.user_id, *[row.user_id for row in db.query(AssistantMember).filter_by(session_id=session_id)]]
    people = db.query(models.User).filter(models.User.id.in_(ids)).order_by(models.User.id).all()
    return [{"user_id": person.id, "name": person.display_name,
             "role": "owner" if person.id == session.user_id else "contributor",
             "active": person.is_active, "is_self": person.id == user.id} for person in people]


@router.post("/sessions/{session_id}/members", status_code=201)
def invite(session_id: int, payload: MemberIn, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    session = owner_session(db, user, session_id)
    if not session.task_code:
        raise HTTPException(409, "请先创建关联审核任务的会话，再邀请专家共享材料")
    contexts = [event.payload.get('task_code') for event in db.query(AssistantEvent).filter_by(session_id=session_id)
                if event.payload.get('event') == 'task_context']
    if any(code != session.task_code for code in contexts):
        raise HTTPException(409, '此会话含跨任务分析，请另建单任务共享讨论；原会话保留。')
    target = db.get(models.User, payload.user_id)
    if not target or not target.is_active or target.role != models.Role.REVIEWER or not task_for_user(db, target, session.task_code):
        raise HTTPException(404, "专家不存在或无权访问此任务")
    if target.id == session.user_id or db.get(AssistantMember, (session_id, target.id)):
        return {"joined": True}
    # A private answer may contain personal text even when no citation was
    # selected. Preserve the room instead of granting its history to invitees.
    personal_access = any((row.payload.get('event') == 'step'
        and row.payload.get('step', {}).get('key') == 'personal-knowledge-accessed')
        or (row.payload.get('event') == 'tool' and row.payload.get('tool', {}).get('personal_accessed') is True)
        for row in db.query(AssistantEvent).filter_by(session_id=session_id))
    personal_citation = any(citation.get('library') == 'personal'
        for message in session.messages for citation in (message.citations or []) if isinstance(citation, dict))
    if personal_access or personal_citation:
        raise HTTPException(409, '此会话含个人资料，请另建关联任务的共享讨论；原会话及资料保留。')
    if not db.query(AssistantMember).filter_by(session_id=session_id).first() and db.query(AssistantRun).filter_by(active_session_id=session_id).first():
        raise HTTPException(409, '本人会话正在读取资料，请等本轮结束后再邀请，避免将个人资料带入共享讨论。')
    db.add(AssistantMember(session_id=session_id, user_id=target.id, invited_by=user.id))
    db.add(AssistantAudit(session_id=session_id, actor_id=user.id, subject_id=target.id, action="member_invited"))
    public_event(db, session_id, {"event": "members_changed", "action": "joined",
                                "subject_id": target.id, "subject_name": target.display_name,
                                "actor_id": user.id, "created_at": datetime.now(timezone.utc).isoformat()})
    session.updated_at = datetime.now(timezone.utc)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if not db.get(AssistantMember, (session_id, target.id)):
            raise
    return {"joined": True}


@router.delete("/sessions/{session_id}/members/{user_id}")
def revoke(session_id: int, user_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    owner_session(db, user, session_id)
    member = db.get(AssistantMember, (session_id, user_id))
    if not member:
        raise HTTPException(404, "会话成员不存在")
    target = db.get(models.User, user_id)
    db.delete(member)
    db.add(AssistantAudit(session_id=session_id, actor_id=user.id, subject_id=user_id, action="member_revoked"))
    public_event(db, session_id, {"event": "members_changed", "action": "removed",
                                "subject_id": user_id, "subject_name": target.display_name,
                                "actor_id": user.id, "created_at": datetime.now(timezone.utc).isoformat()})
    # A revoked initiator cannot keep a model run alive with historical authority.
    for run in db.query(AssistantRun).filter_by(active_session_id=session_id, user_id=user_id):
        run.status = "cancelled"
        task = workers.get(run.id)
        if task:
            task.get_loop().call_soon_threadsafe(task.cancel)
    db.commit()
    return {"removed": True}


@router.post("/sessions/{session_id}/messages", response_model=AssistantMessageOut, status_code=201)
def discuss(session_id: int, payload: AssistantChatIn, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    session = session_for_user(db, session_id, user)
    from ..assistant_collaboration import selected_task_code
    selected_task_code(db, user, session, payload)
    message = add_discussion(db, session, user, payload.content)
    result = AssistantMessageOut.model_validate(message).model_copy(update=author_out(db, message))
    public_event(db, session_id, {"event": "discussion", "message": result.model_dump(mode="json")})
    db.commit()
    return result


def _admit_start_run(session_id, payload, db, user):
    session = session_for_user(db, session_id, user)
    from ..assistant_collaboration import selected_task_code
    selected_task_code(db, user, session, payload)
    if payload.skill_id and not get_skill_for_user(db, user.id, payload.skill_id):
        raise HTTPException(404, "审核技能不存在或未发布")
    run, created = admit_run(db, user, session, payload)
    result = run_out(run)
    # End admission's post-commit refresh transaction before launching work.
    db.rollback()
    return result, created


@router.post("/sessions/{session_id}/runs", status_code=202, response_model=AssistantRunOut)
async def start_run(session_id: int, payload: AssistantChatIn, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    result, created = await run_in_threadpool(_admit_start_run, session_id, payload, db, user)
    if created:
        launch_run(db, result['id'], payload.content, payload.skill_id, payload.source_policy, payload.knowledge_scope)
    return result


@router.get("/sessions/{session_id}/events", response_model=AssistantEventPage)
def events(session_id: int, after_id: int = Query(default=0, ge=0), run_id: str | None = None,
           db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    session_for_user(db, session_id, user)
    expire_runs(db, session_id)
    # Read activity before events. A worker can commit its terminal event and
    # release the slot between SELECTs; reading events first could then report
    # no active run while omitting the run_end that tells clients to stop.
    active = db.query(AssistantRun).filter_by(active_session_id=session_id).first()
    query = db.query(AssistantEvent).filter(AssistantEvent.session_id == session_id, AssistantEvent.id > after_id)
    if run_id:
        query = query.filter(AssistantEvent.run_id == run_id)
    rows = query.order_by(AssistantEvent.id).limit(100).all()
    return {"events": [{"id": row.id, "run_id": row.run_id, **row.payload} for row in rows],
            "cursor": rows[-1].id if rows else after_id, "has_more": len(rows) == 100,
            "active_run": run_out(active) if active else None}


@router.post("/sessions/{session_id}/runs/{run_id}/cancel", response_model=AssistantRunOut)
def cancel_run(session_id: int, run_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    session = session_for_user(db, session_id, user)
    run = db.get(AssistantRun, run_id)
    if not run or run.session_id != session_id:
        raise HTTPException(404, "运行不存在")
    if user.id not in (run.user_id, session.user_id):
        raise HTTPException(403, "仅发起者或会话创建者可停止运行")
    if run.status == "running":
        from ..assistant_collaboration import retain_unfinished_answer
        retain_unfinished_answer(db, run, "本轮已停止，已保存取得的内容与来源。")
        run.status = "cancelled"
        db.add(AssistantAudit(session_id=session_id, actor_id=user.id, action="run_cancelled"))
        task = workers.get(run.id)
        if task:
            task.get_loop().call_soon_threadsafe(task.cancel)
        else:
            run.active_session_id = None
            public_event(db, session_id, {"event": "run_end", "status": "cancelled"}, run.id)
        db.commit()
    return run_out(run)


@router.get("/sessions/{session_id}/audit")
def audit(session_id: int, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    owner_session(db, user, session_id)
    return [{"id": row.id, "actor_id": row.actor_id, "subject_id": row.subject_id,
             "action": row.action, "created_at": row.created_at} for row in db.query(AssistantAudit).filter_by(session_id=session_id).order_by(AssistantAudit.id.desc()).limit(100)]
