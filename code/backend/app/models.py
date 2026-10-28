"""ORM 模型 —— 兼并版（原有模型 + schema_postgres.sql v2）。

合并策略：
  · 保留全部已有类，字段/关系不变，向后兼容
  · 为已有类补充 SQL v2 新增字段（均可空，平滑迁移）
  · 新增 SQL v2 独有模型：DocType / DocField / Supplement / ReviewTodo / ReviewSummary

表名对照（新模型使用 t_ 前缀与 schema_postgres.sql 对齐；旧表名保持不变）：
  users              ← t_user
  customers          ← t_customer
  review_tasks       ← t_review_task   (+updated_at)
  documents          ← t_doc           (+doc_category / file_name / supplement_id / updated_at；
                                        fields / field_sources JSON 过渡期保留)
  check_results      ← t_rule_result   (+dimension_label / compare_type / rule_logic /
                                        doc1_* / value1 / doc2_* / value2; +SKIP 状态)
  t_doc_type         ← 新增（文件类型字典）
  t_doc_field        ← 新增（每字段一行）
  t_supplement       ← 新增（一任务多次补件）
  t_review_todo      ← 新增（智能审核待办项）
  t_review_summary   ← 新增（多版本审核总结）
"""
import datetime as dt
import enum
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base
from .assistant_timestamps import AssistantUTCDateTime


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# ============================================================
# 权限（RBAC 雏形）
# ============================================================
class Role(str, enum.Enum):
    OPERATOR = "operator"   # 业务经办人
    REVIEWER = "reviewer"   # 审核人员


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(128))
    hashed_password: Mapped[str] = mapped_column(String(256))
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.REVIEWER)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


# ============================================================
# AI 助手会话（用户级隔离，供流式助手与审计使用）
# ============================================================
class AssistantSession(Base):
    __tablename__ = "assistant_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(128), default="新会话")
    task_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    created_at: Mapped[dt.datetime] = mapped_column(AssistantUTCDateTime(), default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(AssistantUTCDateTime(), default=_now, onupdate=_now)

    messages: Mapped[list["AssistantMessage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="AssistantMessage.id"
    )


class AssistantMessage(Base):
    __tablename__ = "assistant_messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("assistant_sessions.id"), index=True)
    role: Mapped[str] = mapped_column(String(16))  # user / assistant
    content: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(16), default="completed")
    steps: Mapped[list] = mapped_column(JSON, default=list)
    citations: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[dt.datetime] = mapped_column(AssistantUTCDateTime(), default=_now)

    session: Mapped["AssistantSession"] = relationship(back_populates="messages")


# ============================================================
# 业务实体
# ============================================================

class Customer(Base):
    """客户主数据（t_customer）。"""
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(256), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    tasks: Mapped[list["ReviewTask"]] = relationship(back_populates="customer")


class DocType(Base):
    """文件类型字典（t_doc_type）：新增类型 INSERT 一行即可，无需改表结构。"""
    __tablename__ = "t_doc_type"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)   # FACILITY_LETTER …
    name_cn: Mapped[str] = mapped_column(String(128))
    category: Mapped[str] = mapped_column(String(16))   # 核心业务文件 / 支持性文件
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    create_time: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class DocumentType(str, enum.Enum):
    """文件类型枚举（向后兼容；取值与 t_doc_type.code 一一对应）。"""
    FACILITY_LETTER = "FACILITY_LETTER"
    DRAWDOWN_INSTRUCTION = "DRAWDOWN_INSTRUCTION"
    PAYMENT_INSTRUCTION = "PAYMENT_INSTRUCTION"
    COMMERCIAL_CONTRACT = "COMMERCIAL_CONTRACT"
    COMMERCIAL_ORDER = "COMMERCIAL_ORDER"
    WAYBILL = "WAYBILL"
    CUSTOMS_DECLARATION = "CUSTOMS_DECLARATION"
    PROFORMA_INVOICE = "PROFORMA_INVOICE"


class TaskStatus(str, enum.Enum):
    PENDING = "pending"                    # 待处理
    AI_REVIEWING = "ai_reviewing"          # 智能审核中
    TO_RECHECK = "to_recheck"              # 待复核
    NEED_SUPPLEMENT = "need_supplement"    # 待补件
    COMPLETED = "completed"               # 已完成


class ReviewTask(Base):
    """审核任务（t_review_task）。"""
    __tablename__ = "review_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id"), index=True, nullable=True
    )
    borrower: Mapped[str] = mapped_column(String(256))   # 冗余自 customer.name，便于直接展示
    drawdown_currency: Mapped[str] = mapped_column(String(8))
    drawdown_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    status: Mapped[TaskStatus] = mapped_column(Enum(TaskStatus), default=TaskStatus.PENDING)
    needs_recheck: Mapped[bool] = mapped_column(Boolean, default=False)
    # 审核人退回补件时填写的说明（经办人补件时可见）
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 经办人补件时填写的说明（审核人复核时可见）
    supplement_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    # 新增：与 t_review_task.update_time 对齐
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    customer: Mapped["Customer | None"] = relationship(back_populates="tasks")
    documents: Mapped[list["Document"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    results: Mapped[list["CheckResult"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    # 新增
    supplements: Mapped[list["Supplement"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    todos: Mapped[list["ReviewTodo"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    summaries: Mapped[list["ReviewSummary"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )


class Document(Base):
    """单据文件主表（t_doc）。

    fields / field_sources JSON 过渡期保留；
    新增 doc_category / file_name / supplement_id / updated_at 与 SQL v2 对齐。
    """
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    doc_code: Mapped[str] = mapped_column(String(64))
    type_code: Mapped[DocumentType] = mapped_column(Enum(DocumentType))
    # 过渡期保留的 JSON 字段
    fields: Mapped[dict] = mapped_column(JSON, default=dict)
    field_sources: Mapped[dict] = mapped_column(JSON, default=dict)
    pdf_file: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 新增：与 t_doc 对齐
    doc_category: Mapped[str | None] = mapped_column(String(16), nullable=True)   # 核心业务文件 / 支持性文件
    file_name: Mapped[str | None] = mapped_column(String(256), nullable=True)     # 中文名称
    # use_alter=True 解决 Document ↔ Supplement 循环外键，生成时以 ALTER TABLE 补充
    supplement_id: Mapped[int | None] = mapped_column(
        ForeignKey("t_supplement.id", use_alter=True, name="fk_doc_supplement_id"),
        nullable=True,
    )
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    task: Mapped["ReviewTask"] = relationship(back_populates="documents")
    supplement: Mapped["Supplement | None"] = relationship(
        "Supplement", back_populates="documents", foreign_keys=[supplement_id]
    )
    field_verifications: Mapped[list["FieldVerification"]] = relationship(
        "FieldVerification",
        order_by="FieldVerification.id",
        cascade="all, delete-orphan",
    )
    # 新增：逐字段明细行
    doc_fields: Mapped[list["DocField"]] = relationship(
        "DocField", back_populates="document", cascade="all, delete-orphan"
    )


class DocField(Base):
    """文件字段明细表（t_doc_field）：每个识别字段一行，含置信度与定位框。"""
    __tablename__ = "t_doc_field"

    id: Mapped[int] = mapped_column(primary_key=True)
    doc_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    doc_type: Mapped[str | None] = mapped_column(String(32), nullable=True)   # 冗余，减少关联
    field_key: Mapped[str] = mapped_column(String(64), index=True)
    field_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    field_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    bbox: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    is_edited: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(String(16), default="ocr")   # ocr / manual
    create_time: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    update_time: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    document: Mapped["Document"] = relationship("Document", back_populates="doc_fields")


class Supplement(Base):
    """补件记录（t_supplement）：一个任务可多次补件，区分字段值补件与文件补件。"""
    __tablename__ = "t_supplement"
    __table_args__ = (
        UniqueConstraint("task_id", "seq", name="uk_supp_task_seq"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)                            # 第几次补件 1,2,3…
    supplement_type: Mapped[str] = mapped_column(String(16))             # field / file
    require_note: Mapped[str | None] = mapped_column(Text, nullable=True)   # 审核人填写
    supply_note: Mapped[str | None] = mapped_column(Text, nullable=True)    # 经办人填写
    field_value: Mapped[str | None] = mapped_column(Text, nullable=True)    # type=field 时
    target_doc_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True)
    target_field_id: Mapped[int | None] = mapped_column(ForeignKey("t_doc_field.id"), nullable=True)
    file_name: Mapped[str | None] = mapped_column(String(256), nullable=True)   # type=file 时
    file_doc_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="requested")
    # requested / supplied / accepted / rejected
    required_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    supplied_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    create_time: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    supply_time: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    task: Mapped["ReviewTask"] = relationship("ReviewTask", back_populates="supplements")
    documents: Mapped[list["Document"]] = relationship(
        "Document", back_populates="supplement", foreign_keys="Document.supplement_id"
    )
    target_doc: Mapped["Document | None"] = relationship(
        "Document", foreign_keys=[target_doc_id]
    )
    file_doc: Mapped["Document | None"] = relationship(
        "Document", foreign_keys=[file_doc_id]
    )
    target_field: Mapped["DocField | None"] = relationship("DocField")


class CheckStatus(str, enum.Enum):
    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    SKIP = "skip"   # 新增：专项移交，对应 t_rule_result.status='skip'


class CheckResult(Base):
    """规则审核结果（t_rule_result）。

    新增字段与 SQL v2 对齐：dimension_label / compare_type / rule_logic /
    doc1_* / value1 / doc2_* / value2；原有 detail JSON 保留。
    """
    __tablename__ = "check_results"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    rule_id: Mapped[str] = mapped_column(String(64))
    rule_name: Mapped[str] = mapped_column(String(256))
    dimension: Mapped[str] = mapped_column(String(8))
    # 新增
    dimension_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    compare_type: Mapped[str | None] = mapped_column(String(16), nullable=True)   # single / pairwise
    rule_logic: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 比对对象 1（主字段）
    doc1_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True)
    doc1_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    field1_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    field1_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    value1: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 比对对象 2（两两比对时有；单文件自校验时为空）
    doc2_id: Mapped[int | None] = mapped_column(ForeignKey("documents.id"), nullable=True)
    doc2_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    field2_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    field2_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    value2: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 原有字段保留
    status: Mapped[CheckStatus] = mapped_column(Enum(CheckStatus))
    why: Mapped[str] = mapped_column(Text, default="")
    suggestion: Mapped[str] = mapped_column(Text, default="")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    task: Mapped["ReviewTask"] = relationship(back_populates="results")


class ReviewTodo(Base):
    """智能审核待办/待处理项（t_review_todo）：人工处置队列。"""
    __tablename__ = "t_review_todo"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("review_tasks.id", ondelete="CASCADE"), index=True
    )
    todo_type: Mapped[str] = mapped_column(String(16))      # hint 提示 / special 专项审核
    rule_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str] = mapped_column(String(256))
    dimension: Mapped[str | None] = mapped_column(String(8), nullable=True)
    dimension_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    suggestion: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    review_opinion: Mapped[str | None] = mapped_column(Text, nullable=True)
    handle_status: Mapped[str] = mapped_column(String(16), default="pending")
    # pending / acknowledged / kept / resolved
    handled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    handle_time: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    create_time: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    task: Mapped["ReviewTask"] = relationship("ReviewTask", back_populates="todos")


class ReviewSummary(Base):
    """审核总结（t_review_summary）：一个任务可有多个版本。"""
    __tablename__ = "t_review_summary"
    __table_args__ = (
        UniqueConstraint("task_id", "version", name="uk_summary_task_version"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("review_tasks.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(256))
    body: Mapped[str] = mapped_column(Text)
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    create_time: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    task: Mapped["ReviewTask"] = relationship("ReviewTask", back_populates="summaries")


class BusinessReviewRun(Base):
    __tablename__ = "business_review_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    input_hash: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(32))
    findings: Mapped[list] = mapped_column(JSON, default=list)
    decision_model: Mapped[dict] = mapped_column(JSON, default=dict)
    advisories: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class VerificationStatus(str, enum.Enum):
    CONFIRMED = "confirmed"
    ABSENT_IN_SOURCE = "absent_in_source"
    MASKED_IN_SOURCE = "masked_in_source"


class FieldVerification(Base):
    """人工核实层：每 (单据, 字段) 一条追加式记录，最新一条为当前有效态。

    与机器回执 `_parsing` 严格分离——`_parsing` 是不可变证据，建单后不得改写；
    本表只由人工动作写入（受鉴权端点），解析代码不得写。
    `status` 只允许 confirmed / absent_in_source / masked_in_source，且后两者
    **只解除"阻断比对"，不得作为通过依据**。
    """
    __tablename__ = "field_verifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    field_key: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[VerificationStatus] = mapped_column(Enum(VerificationStatus))
    basis_note: Mapped[str] = mapped_column(Text, default="")
    source_ref: Mapped[str] = mapped_column(Text, default="")
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class BusinessReviewEvent(Base):
    __tablename__ = "business_review_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("business_review_runs.id"), index=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    finding_id: Mapped[str | None] = mapped_column(String(96), nullable=True)
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text, default="")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
