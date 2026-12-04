"""ORM 模型 —— 垂直切片子集 + 权限雏形。

完整 ER 图见 GeneratedACD/architecture.md（17 实体）。本切片只落地验证
R04（提款币种校验）所需的最小实体 + 鉴权所需的用户/角色。
后续扩展时在此文件按 ER 图继续补充其余实体即可。
"""
import datetime as dt
import enum
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    BigInteger,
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
# 业务实体（切片子集）
# ============================================================
class Customer(Base):
    """客户主数据：客户号 + 客户名称。

    客户号 `customer_no` 为对外展示/检索的业务编号（唯一），`name` 为客户名称。
    创建审核任务时按客户号关联到 ReviewTask。
    """
    __tablename__ = "customers"

    id: Mapped[int] = mapped_column(primary_key=True)
    customer_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)  # C0001
    name: Mapped[str] = mapped_column(String(256), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    tasks: Mapped[list["ReviewTask"]] = relationship(back_populates="customer")


class DocumentType(str, enum.Enum):
    CGT_FACILITY = "CGT_FACILITY"
    CGT_GUARANTEE = "CGT_GUARANTEE"
    CGT_RESOLUTION = "CGT_RESOLUTION"
    CGT_RM = "CGT_RM"
    CGT_ANNUAL = "CGT_ANNUAL"
    CGT_CHANGE = "CGT_CHANGE"
    CGT_INCORPORATION = "CGT_INCORPORATION"
    CGT_ARTICLES = "CGT_ARTICLES"
    CGT_LEGAL = "CGT_LEGAL"
    CGT_IDENTITY = "CGT_IDENTITY"
    CGT_LAWYER_CONFIRMATION = "CGT_LAWYER_CONFIRMATION"
    CGT_WAIVER = "CGT_WAIVER"
    CGT_TRANSLATION = "CGT_TRANSLATION"
    PG_FACILITY = "PG_FACILITY"
    PG_GUARANTEE = "PG_GUARANTEE"
    PG_NOTE = "PG_NOTE"
    PG_AUTHORIZATION = "PG_AUTHORIZATION"
    PG_LEGAL = "PG_LEGAL"
    PG_IDENTITY = "PG_IDENTITY"
    PG_LAWYER_CONFIRMATION = "PG_LAWYER_CONFIRMATION"
    PG_WAIVER = "PG_WAIVER"
    PG_TRANSLATION = "PG_TRANSLATION"
    PG_REGISTRATION = "PG_REGISTRATION"
    PG_RM = "PG_RM"
    FACILITY_LETTER = "FACILITY_LETTER"
    DRAWDOWN_INSTRUCTION = "DRAWDOWN_INSTRUCTION"
    PAYMENT_INSTRUCTION = "PAYMENT_INSTRUCTION"
    COMMERCIAL_CONTRACT = "COMMERCIAL_CONTRACT"
    COMMERCIAL_ORDER = "COMMERCIAL_ORDER"
    WAYBILL = "WAYBILL"
    CUSTOMS_DECLARATION = "CUSTOMS_DECLARATION"
    PROFORMA_INVOICE = "PROFORMA_INVOICE"


class TaskStatus(str, enum.Enum):
    PENDING = "pending"                     # 待处理：经办人创建后 / 补件后，等待审核人开始智能审核
    AI_REVIEWING = "ai_reviewing"           # 智能审核中：审核人已启动 AI 智能审核
    TO_RECHECK = "to_recheck"               # 待复核：智能审核完成，等待审核人复核并完成
    NEED_SUPPLEMENT = "need_supplement"     # 待补件：审核人退回，需经办人补充材料
    COMPLETED = "completed"                 # 已完成：审核通过，已归档


class ReviewTask(Base):
    __tablename__ = "review_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_code: Mapped[str] = mapped_column(String(64), unique=True, index=True)  # 2026-0001（自增生成）
    customer_id: Mapped[int | None] = mapped_column(
        ForeignKey("customers.id"), index=True, nullable=True
    )
    # Case-local identity entered by the operator; deliberately independent of Customer master data.
    case_customer_no: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    customer_name_zh: Mapped[str | None] = mapped_column(String(256), nullable=True)
    customer_name_en: Mapped[str | None] = mapped_column(String(256), nullable=True)
    association_confirmation_required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    association_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    borrower: Mapped[str] = mapped_column(String(256))
    drawdown_currency: Mapped[str] = mapped_column(String(8))
    # 金额未提取到时为 NULL；不允许用 0 冒充"没识别到"
    drawdown_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    status: Mapped[TaskStatus] = mapped_column(Enum(TaskStatus), default=TaskStatus.PENDING)

    # 字段被编辑（经办人/审核人修改抓取内容）后置 True，提示需重新核对；
    # 重新核对（run_checks）完成后置回 False。
    needs_recheck: Mapped[bool] = mapped_column(Boolean, default=False)

    # 审核人退回补件时填写的说明（经办人补件时可见）
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 经办人补件时填写的说明（审核人复核时可见）
    supplement_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    # 被指派的终审复核者（经办人提交终审时选定）。对该任务**只读**，
    # 另加「终审决定」：退回经办人修改 / 微调最终结论草稿并放行归档。
    # 不含改字段 / 跑核对等经办写动作。为空表示尚未提交终审。
    assigned_reviewer_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"), nullable=True, index=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    customer: Mapped["Customer | None"] = relationship(back_populates="tasks")
    documents: Mapped[list["Document"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    results: Mapped[list["CheckResult"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    supplements: Mapped[list["Supplement"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", order_by="Supplement.seq"
    )


class ParsingTaskSubmission(Base):
    """One persisted task per automatic upload, including after a lost response."""
    __tablename__ = "parsing_task_submissions"

    run_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), unique=True)
    task: Mapped["ReviewTask"] = relationship()


class ExecutionRequest(Base):
    """Immutable execution identity/input and result; queue owns all lifecycle state."""
    __tablename__ = 'execution_requests'

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    stage: Mapped[str] = mapped_column(String(16), index=True)
    batch_id: Mapped[str] = mapped_column(String(64), index=True)
    input_version: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    job_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey('review_tasks.id'), nullable=True, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    doc_code: Mapped[str] = mapped_column(String(64))  # F1 / PI-01 ...
    type_code: Mapped[DocumentType] = mapped_column(Enum(DocumentType))
    # 结构化抽取字段（OCR 产物）。切片阶段由种子数据直接填充。
    fields: Mapped[dict] = mapped_column(JSON, default=dict)
    # 上传原件相对路径（经 /uploads/<批次>/<文件名> 鉴权读取），可空
    pdf_file: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 字段级定位信息 {field_key: {page, bbox:[x0,y0,x1,y1]}}，供「定位原文」高亮
    field_sources: Mapped[dict] = mapped_column(JSON, default=dict)
    supplement_id: Mapped[int | None] = mapped_column(ForeignKey("t_supplement.id"), nullable=True, index=True)

    task: Mapped["ReviewTask"] = relationship(back_populates="documents")
    supplement: Mapped["Supplement | None"] = relationship(back_populates="documents")
    # 人工核实层：追加式历史（规则门禁按 id 最大取当前态；随单据一并删除）
    field_verifications: Mapped[list["FieldVerification"]] = relationship(
        "FieldVerification",
        order_by="FieldVerification.id",
        cascade="all, delete-orphan",
    )


class Supplement(Base):
    """Submitted supplement batches; detailed prior originals remain in review events."""
    __tablename__ = "t_supplement"
    __table_args__ = (UniqueConstraint("task_id", "seq", name="uk_supp_task_seq"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    supplement_type: Mapped[str] = mapped_column(String(16))
    require_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    supply_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="supplied")
    supplied_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    create_time: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    supply_time: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    task: Mapped["ReviewTask"] = relationship(back_populates="supplements")
    documents: Mapped[list["Document"]] = relationship(back_populates="supplement")


class CheckStatus(str, enum.Enum):
    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    SKIP = "skip"  # 规则不适用（字段为空且非必填 / 需专项能力），保留展示


class CheckResult(Base):
    __tablename__ = "check_results"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("review_tasks.id"), index=True)
    rule_id: Mapped[str] = mapped_column(String(64))         # R04 / DRAWDOWN_VS_FACILITY_LETTER__CURRENCY
    rule_name: Mapped[str] = mapped_column(String(256))
    rule_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 规则序号（明细规则表 1~33），0 表示未归入序号
    sub_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")   # 明细序号（同一规则序号下的子规则序号）
    dimension: Mapped[str] = mapped_column(String(8))         # A~F
    status: Mapped[CheckStatus] = mapped_column(Enum(CheckStatus))
    why: Mapped[str] = mapped_column(Text, default="")
    suggestion: Mapped[str] = mapped_column(Text, default="")
    detail: Mapped[dict] = mapped_column(JSON, default=dict)  # 判定明细 diff
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    task: Mapped["ReviewTask"] = relationship(back_populates="results")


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
    CONFIRMED = "confirmed"                     # 值已核实
    ABSENT_IN_SOURCE = "absent_in_source"       # 原件不存在此字段（必须带 source_ref）
    MASKED_IN_SOURCE = "masked_in_source"       # 原件被 mask，值由组织方补足（必须带 source_ref）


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
    basis_note: Mapped[str] = mapped_column(Text, default="")          # 理由可空，但必须留痕
    source_ref: Mapped[str] = mapped_column(Text, default="")          # absent_*/masked_* 必填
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
