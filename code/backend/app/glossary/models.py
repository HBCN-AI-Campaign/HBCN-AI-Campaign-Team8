"""Additive tables in the existing business schema. Explicit migration only."""
from sqlalchemy import ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from ..database import Base
from ..models import _now
from ..assistant_timestamps import AssistantUTCDateTime


class GlossaryEntry(Base):
    __tablename__ = 'glossary_entries'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    content: Mapped[dict] = mapped_column(JSON)
    __mapper_args__ = {'version_id_col': revision}


class GlossaryRevision(Base):
    __tablename__ = 'glossary_revisions'
    __table_args__ = (UniqueConstraint('entry_id', 'revision'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    entry_id: Mapped[str] = mapped_column(ForeignKey('glossary_entries.id'), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    before: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after: Mapped[dict] = mapped_column(JSON)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(128))
    reason: Mapped[str] = mapped_column(String(2000), default='')
    created_at = mapped_column(AssistantUTCDateTime(), default=_now)
