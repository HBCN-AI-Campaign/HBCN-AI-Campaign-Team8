"""Small audit record for Maker submissions to the shared RAG library."""
from __future__ import annotations

import datetime as dt
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, Text, UniqueConstraint
from sqlalchemy import select
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base
from . import models as business_models  # register users for the applicant/reviewer FKs


def utc_now():
    return dt.datetime.now(dt.timezone.utc)


class PublicRagSubmission(Base):
    __tablename__ = "assistant_rag_public_submissions"
    __table_args__ = (
        UniqueConstraint("owner_id", "personal_document_id", name="uq_rag_public_submission_owner_doc"),
        Index("ix_rag_public_submission_status", "status", "updated_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    personal_document_id: Mapped[str] = mapped_column(String(36), nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="pending")
    shared_document_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewer_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    rejection_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    events: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)


def event_record(action: str, actor_id: int, actor_name: str, **details) -> dict:
    return {"action": action, "actor_id": actor_id, "actor_name": actor_name,
            "at": utc_now().isoformat(), **details}


def serialize(row: PublicRagSubmission) -> dict:
    return {
        "submission_id": row.id,
        "document_id": row.shared_document_id or row.personal_document_id,
        "personal_document_id": row.personal_document_id,
        "content_sha256": row.content_sha256,
        "title": row.title,
        "scope": row.scope,
        "status": row.status,
        "shared_document_id": row.shared_document_id,
        "applicant_id": row.owner_id,
        "reviewer_id": row.reviewer_id,
        "reviewer_name": row.reviewer_name,
        "rejection_reason": row.rejection_reason,
        "events": list(row.events or []),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "source_url": f"/api/assistant/v1/rag/public-submissions/{row.id}/source",
        "reader_url": f"/api/assistant/v1/rag/public-submissions/{row.id}/content",
    }


def list_published(db) -> list[PublicRagSubmission]:
    return list(db.scalars(select(PublicRagSubmission).where(
        PublicRagSubmission.status == "published").order_by(PublicRagSubmission.title,
        PublicRagSubmission.id)))


def list_owned(db, owner_id: int) -> list[PublicRagSubmission]:
    return list(db.scalars(select(PublicRagSubmission).where(
        PublicRagSubmission.owner_id == owner_id).order_by(PublicRagSubmission.updated_at.desc(),
        PublicRagSubmission.id)))


def validate_published_document(db, document_id: str, content_sha256: str | None) -> PublicRagSubmission | None:
    """Look up a public UUID. If supplied, require an exact approved version."""
    query = select(PublicRagSubmission).where(
        PublicRagSubmission.shared_document_id == document_id,
        PublicRagSubmission.status == "published")
    if content_sha256 is not None:
        query = query.where(PublicRagSubmission.content_sha256 == content_sha256)
    return db.scalar(query.order_by(PublicRagSubmission.id.desc()).limit(1))
