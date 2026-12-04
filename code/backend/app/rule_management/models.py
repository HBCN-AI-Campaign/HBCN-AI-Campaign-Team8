"""Small persistent catalog; revisions carry their own append-only audit."""
import datetime as dt

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text, event
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base
from .. import models as business_models  # register users for the existing actor FK


class RuleSet(Base):
    __tablename__ = "rule_management_sets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    business_stage: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    definition: Mapped[dict] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)


class RuleHead(Base):
    __tablename__ = "rule_management_heads"

    rule_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    current_version: Mapped[int] = mapped_column(Integer)
    rule_set_id: Mapped[str] = mapped_column(String(64), default="disbursement", server_default="disbursement", index=True)


class RuleRevision(Base):
    __tablename__ = "rule_management_revisions"

    rule_id: Mapped[str] = mapped_column(ForeignKey("rule_management_heads.rule_id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    definition: Mapped[dict] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean)
    previous_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(128))
    action: Mapped[str] = mapped_column(String(32))
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: dt.datetime.now(dt.timezone.utc))


@event.listens_for(RuleRevision, "before_update")
@event.listens_for(RuleRevision, "before_delete")
def immutable_revision(*_):
    raise ValueError("Rule revisions are append-only; save a new version")


TABLES = [RuleSet.__table__, RuleHead.__table__, RuleRevision.__table__]
