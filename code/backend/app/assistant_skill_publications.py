"""Frozen instruction-only skill submissions and approved public snapshots."""
from __future__ import annotations

import datetime as dt
import hashlib
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import ForeignKey, Index, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from . import models
from .assistant_models import AssistantCustomSkill
from .assistant_timestamps import AssistantUTCDateTime
from .database import Base


def now():
    return dt.datetime.now(dt.timezone.utc)


class SkillPublication(Base):
    __tablename__ = 'assistant_skill_publications'
    __table_args__ = (Index('ix_skill_publication_status', 'status', 'created_at'),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    owner_id: Mapped[int] = mapped_column(ForeignKey('users.id'), nullable=False)
    submitter_name: Mapped[str] = mapped_column(String(128), nullable=False)
    # No FK to the personal draft: deleting it must preserve approvals and evidence.
    skill_id: Mapped[str] = mapped_column(String(64), nullable=False)
    revision: Mapped[int] = mapped_column(nullable=False)
    document: Mapped[str] = mapped_column(Text, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='pending')
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    reviewer_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    review_reason: Mapped[str] = mapped_column(Text, nullable=False, default='')
    public_skill_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    created_at: Mapped[dt.datetime] = mapped_column(AssistantUTCDateTime(), nullable=False, default=now)
    decided_at: Mapped[dt.datetime | None] = mapped_column(AssistantUTCDateTime(), nullable=True)


class SkillPublicationIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    expected_revision: int = Field(ge=1)


class SkillPublicationReviewIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: str = Field(pattern=r'^(approved|rejected)$')
    reason: str = Field(default='', max_length=1000)


def snapshot_skill(row):
    from .assistant_skills import _parse_skill
    skill = _parse_skill(row.skill_id, row.document)
    if not skill:
        raise HTTPException(409, '冻结的技能正文无法读取，请核对申请')
    # Publication never grants extra tools, regardless of the stored frontmatter.
    skill['permissions'] = []
    return skill


def serialize(row, user):
    skill = snapshot_skill(row)
    return dict(id=row.id, skill_id=row.skill_id, revision=row.revision,
        content_sha256=row.content_sha256, name=skill['name'], desc=skill['desc'],
        instructions=skill['instructions'], status=row.status, submitter_name=row.submitter_name,
        reviewer_name=row.reviewer_name, review_reason=row.review_reason,
        public_skill_id=row.public_skill_id, created_at=row.created_at.isoformat(),
        decided_at=row.decided_at.isoformat() if row.decided_at else None,
        can_review=user.role == models.Role.REVIEWER and row.owner_id != user.id and row.status == 'pending')


def submit(db, user, skill_id, expected_revision):
    personal = db.scalar(select(AssistantCustomSkill).where(
        AssistantCustomSkill.id == skill_id, AssistantCustomSkill.user_id == user.id).with_for_update())
    if personal is None:
        raise HTTPException(404, '个人技能不存在')
    if personal.revision != expected_revision:
        raise HTTPException(409, '技能已更新，请刷新后提交当前版本')
    existing = db.scalar(select(SkillPublication).where(SkillPublication.owner_id == user.id,
        SkillPublication.skill_id == skill_id, SkillPublication.revision == expected_revision,
        SkillPublication.status.in_(['pending', 'approved'])).order_by(SkillPublication.created_at.desc()).limit(1))
    if existing:
        return existing
    row = SkillPublication(owner_id=user.id, submitter_name=user.display_name,
        skill_id=skill_id, revision=personal.revision, document=personal.document,
        content_sha256=hashlib.sha256(personal.document.encode('utf-8')).hexdigest(), status='pending')
    snapshot_skill(row)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def review(db, user, publication_id, payload):
    row = db.scalar(select(SkillPublication).where(SkillPublication.id == publication_id).with_for_update())
    if row is None:
        raise HTTPException(404, '技能申请不存在')
    if row.owner_id == user.id:
        raise HTTPException(403, '申请人不能审批或退回自己的公共技能')
    if row.status != 'pending':
        if row.status == payload.decision:
            return row
        raise HTTPException(409, '只有待审批的技能申请可以处理')
    reason = payload.reason.strip()
    if payload.decision == 'rejected' and not reason:
        raise HTTPException(422, '请填写退回原因')
    row.status = payload.decision
    row.reviewer_id = user.id
    row.reviewer_name = user.display_name
    row.review_reason = reason
    row.decided_at = now()
    if payload.decision == 'approved':
        row.public_skill_id = 'public-skill-' + uuid4().hex
    db.commit()
    db.refresh(row)
    return row


def public_skill(row):
    skill = snapshot_skill(row)
    skill.update(id=row.public_skill_id, owner=f'公共技能 · {row.submitter_name}',
        is_custom=False, editable=False, is_public=True, revision=row.revision)
    return skill


def list_public_skills(db):
    rows = db.scalars(select(SkillPublication).where(SkillPublication.status == 'approved').order_by(
        SkillPublication.decided_at.desc(), SkillPublication.id)).all()
    return [public_skill(row) for row in rows]


def get_public_skill(db, skill_id):
    if not skill_id.startswith('public-skill-'):
        return None
    row = db.scalar(select(SkillPublication).where(SkillPublication.public_skill_id == skill_id,
                                                  SkillPublication.status == 'approved'))
    return public_skill(row) if row else None
