"""Shared immutable mail versions; no task-schema or chat write capability."""
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def now():
    return datetime.now(timezone.utc)


class WorkbenchMailState(Base):
    __tablename__ = 'workbench_mail_states'
    task_id: Mapped[int] = mapped_column(ForeignKey('review_tasks.id'), primary_key=True)
    current_version_id: Mapped[int | None] = mapped_column(ForeignKey('workbench_mail_versions.id'), nullable=True)
    sync_status: Mapped[str] = mapped_column(String(16), default='not_synced')
    sync_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_run_id: Mapped[int | None] = mapped_column(ForeignKey('business_review_runs.id'), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WorkbenchMailVersion(Base):
    __tablename__ = 'workbench_mail_versions'
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey('review_tasks.id'), index=True)
    parent_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recipient: Mapped[str] = mapped_column(Text, default='')
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(2), default='zh')
    review_run_id: Mapped[int | None] = mapped_column(ForeignKey('business_review_runs.id'), nullable=True)
    input_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    findings_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_findings: Mapped[list] = mapped_column(JSON, default=list)
    origin: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    changes_summary: Mapped[str] = mapped_column(Text, default='')
    patch: Mapped[list] = mapped_column(JSON, default=list)
    ai_receipt: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WorkbenchMailReview(Base):
    __tablename__ = 'workbench_mail_reviews'
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey('review_tasks.id'), index=True)
    version_id: Mapped[int] = mapped_column(ForeignKey('workbench_mail_versions.id'), index=True)
    review_run_id: Mapped[int] = mapped_column(ForeignKey('business_review_runs.id'))
    input_hash: Mapped[str] = mapped_column(String(64))
    findings_hash: Mapped[str] = mapped_column(String(64))
    actor_id: Mapped[int] = mapped_column(ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
