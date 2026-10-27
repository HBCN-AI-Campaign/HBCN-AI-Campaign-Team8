"""Authenticated private Skill editing. No code installation or tool grants."""
from uuid import uuid4

import yaml
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, update
from sqlalchemy.orm import Session

from .. import models
from ..assistant_models import AssistantCustomSkill, AssistantUserSkill
from ..assistant_schemas import (AssistantSkillContent, AssistantSkillUpdate,
                                AssistantSkillDetail, AssistantSkillExport)
from ..assistant_skills import get_skill
from ..database import get_db
from ..models import _now
from ..security import get_current_user

router = APIRouter()


def require_skill(db, user, skill_id):
    skill = get_skill(skill_id, db, user)
    if not skill:
        raise HTTPException(404, "技能不存在或无权访问")
    return skill


@router.post("/skills", status_code=201, response_model=AssistantSkillDetail)
def create_skill(payload: AssistantSkillContent, db: Session = Depends(get_db),
                 user: models.User = Depends(get_current_user)):
    row = AssistantCustomSkill(id=f"personal-{uuid4().hex}", user_id=user.id, name=payload.name,
                               description=payload.desc, instructions=payload.instructions)
    db.add(row)
    db.commit()
    return require_skill(db, user, row.id)


@router.get("/skills/{skill_id}", response_model=AssistantSkillDetail)
def detail(skill_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    return require_skill(db, user, skill_id)


@router.get("/skills/{skill_id}/export", response_model=AssistantSkillExport)
def export_skill(skill_id: str, db: Session = Depends(get_db), user: models.User = Depends(get_current_user)):
    skill = require_skill(db, user, skill_id)
    metadata = {"name": skill_id, "description": skill["desc"], "license": skill["license"],
                "metadata": {"displayName": skill["name"], "version": skill["version"]}}
    return {"filename": f"{skill_id}/SKILL.md",
            "content": f"---\n{yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False)}---\n\n{skill['instructions']}\n"}


@router.put("/skills/{skill_id}", response_model=AssistantSkillDetail)
def update_skill(skill_id: str, payload: AssistantSkillUpdate, db: Session = Depends(get_db),
                 user: models.User = Depends(get_current_user)):
    skill = require_skill(db, user, skill_id)
    if not skill.get("can_edit"):
        raise HTTPException(403, "内置技能随版本发布，请创建自己的技能")
    result = db.execute(update(AssistantCustomSkill).where(
        AssistantCustomSkill.id == skill_id, AssistantCustomSkill.user_id == user.id,
        AssistantCustomSkill.revision == payload.revision,
    ).values(name=payload.name, description=payload.desc, instructions=payload.instructions,
             revision=payload.revision + 1, updated_at=_now()))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "技能已被更新，请重新打开详情后再编辑")
    db.commit()
    return require_skill(db, user, skill_id)


@router.delete("/skills/{skill_id}")
def delete_skill(skill_id: str, revision: int, db: Session = Depends(get_db),
                 user: models.User = Depends(get_current_user)):
    skill = require_skill(db, user, skill_id)
    if not skill.get("can_edit"):
        raise HTTPException(403, "不能删除内置技能")
    result = db.execute(delete(AssistantCustomSkill).where(
        AssistantCustomSkill.id == skill_id, AssistantCustomSkill.user_id == user.id,
        AssistantCustomSkill.revision == revision))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "技能已被更新，请刷新后再删除")
    db.execute(delete(AssistantUserSkill).where(AssistantUserSkill.user_id == user.id,
                                              AssistantUserSkill.skill_id == skill_id))
    db.commit()
    return {"deleted": True}
