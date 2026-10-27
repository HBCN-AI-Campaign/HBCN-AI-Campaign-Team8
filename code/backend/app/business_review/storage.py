"""Business-owned records; existing task and result tables are not redefined."""
from datetime import datetime, timezone
import uuid

from sqlalchemy import ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


def now_text():
    return datetime.now(timezone.utc).isoformat()


class BusinessReviewRun(Base):
    __tablename__="business_review_runs"
    __table_args__=(UniqueConstraint("task_id","input_digest",name="uq_business_review_input"),)
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()))
    task_id: Mapped[int]=mapped_column(ForeignKey("review_tasks.id"),index=True)
    input_digest: Mapped[str]=mapped_column(String(64),index=True)
    status: Mapped[str]=mapped_column(String(20),default="running")
    created_by: Mapped[int]=mapped_column(ForeignKey("users.id"))
    snapshot: Mapped[dict]=mapped_column(JSON)
    report: Mapped[dict|None]=mapped_column(JSON,nullable=True)
    error: Mapped[str|None]=mapped_column(Text,nullable=True)
    revision: Mapped[int]=mapped_column(Integer,default=1)
    created_at: Mapped[str]=mapped_column(String(40),default=now_text)


class BusinessReviewAudit(Base):
    __tablename__="business_review_audit"
    id: Mapped[str]=mapped_column(String(36),primary_key=True,default=lambda:str(uuid.uuid4()))
    task_id: Mapped[int]=mapped_column(ForeignKey("review_tasks.id"),index=True)
    run_id: Mapped[str|None]=mapped_column(ForeignKey("business_review_runs.id"),nullable=True)
    user_id: Mapped[int]=mapped_column(ForeignKey("users.id"))
    kind: Mapped[str]=mapped_column(String(32))
    reason: Mapped[str]=mapped_column(Text)
    data: Mapped[dict]=mapped_column(JSON)
    created_at: Mapped[str]=mapped_column(String(40),default=now_text)


