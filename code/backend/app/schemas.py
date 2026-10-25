"""Pydantic DTO。"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, field_validator


# --- auth ---
class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    display_name: str


# --- customers ---
class CustomerOut(BaseModel):
    """客户主数据对外 DTO。"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    customer_no: str
    name: str


# --- documents ---
class DocumentIn(BaseModel):
    doc_code: str
    type_code: str
    fields: dict = {}
    pdf_file: str | None = None       # 原件 PDF 文件名（/pdf/<file> 可预览）
    field_sources: dict = {}          # {field_key: {page, bbox}} 字段定位
    field_confidences: dict = {}      # {field_key: confidence(0~1)} 识别置信度


class DocumentOut(DocumentIn):
    model_config = ConfigDict(from_attributes=True)
    id: int


# --- tasks ---
class TaskCreate(BaseModel):
    # 任务编号由后端自增生成（2026-0001），前端不再传入
    customer_no: str | None = None   # 关联客户号（经办人识别/搜索选定）
    borrower: str
    drawdown_currency: str
    drawdown_amount: float
    documents: list[DocumentIn] = []


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    task_code: str
    customer_no: str | None = None         # 客户号
    customer_name: str | None = None       # 客户名称
    borrower: str
    drawdown_currency: str
    drawdown_amount: float
    status: str
    needs_recheck: bool = False            # 字段被编辑后待重新核对
    created_at: datetime | None = None
    review_comment: str | None = None      # 审核人退回补件说明
    supplement_note: str | None = None     # 经办人补件说明


# --- check results ---
class RuleResultOperandOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    operand_no: int
    role: str | None = None
    doc_id: int | None = None
    doc_type: str | None = None
    doc_code: str | None = None
    field_key: str | None = None
    field_name: str | None = None
    field_value: object | None = None
    field_id: int | None = None


class CheckResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    rule_id: str
    rule_name: str
    dimension: str
    compare_type: str = ""
    operand_count: int = 0
    rule_logic: str = ""
    status: str
    why: str
    suggestion: str
    detail: list = []
    operands: list[RuleResultOperandOut] = []
    short_name: str = ""     # 比对字段短名（= 字段1名字）
    rule_text: str = ""      # 比对规则短说明
    doc1_type: str = ""      # 文件1 类型 code
    doc2_type: str = ""      # 文件2 类型 code（单方校验为空）

    @field_validator("detail", mode="before")
    @classmethod
    def _detail_default(cls, v):
        return v or []


class RunSummary(BaseModel):
    task_code: str
    counts: dict
    results: list[CheckResultOut]


class ReviewSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    task_code: str
    version: int
    title: str
    body: str
    remark: str | None = None
    is_current: bool
    created_at: datetime | None = None


class SummaryGenerateIn(BaseModel):
    feedback: str = ""


# --- 状态流转（审核人操作）---
class StatusAction(BaseModel):
    comment: str = ""       # 审核意见 / 补件说明（可选）


# --- 经办人补件 ---
class SupplementFieldUpdate(BaseModel):
    doc_code: str           # 要修改的单据编号
    field_key: str          # 字段键
    value: object = None    # 新值（字符串 / 数字 / 列表等）


class SupplementIn(BaseModel):
    note: str = ""                                   # 补件说明
    field_updates: list[SupplementFieldUpdate] = []  # 字段级补充 / 更正
    added_files: list[str] = []                      # 新补充的文件名（仅登记，便于展示）


# --- 字段级编辑（经办人/审核人更正抓取内容）---
class DocFieldUpdate(BaseModel):
    field_key: str          # 字段键
    value: object = None    # 新值（字符串 / 数字 / 列表等）


class DocFieldsUpdateIn(BaseModel):
    """批量更新一份单据的若干字段值。"""
    updates: list[DocFieldUpdate] = []


# --- 工作台统计 ---
class DashboardStats(BaseModel):
    total_tasks: int        # 全部（经办人视角=我提交的；审核人视角=系统全部）
    pending: int            # 待处理
    ai_reviewing: int       # 智能审核中
    to_recheck: int         # 待复核
    need_supplement: int    # 待补件
    completed: int          # 已完成


# --- 任务详情（含单据） ---
class TaskDetail(TaskOut):
    documents: list[DocumentOut] = []
    result_counts: dict = {}


# --- 文件解析 Agent（mock）返回 ---
class FieldSource(BaseModel):
    """字段在原件 PDF 中的位置（归一化 bbox，左上角原点）。"""
    page: int = 1
    bbox: list[float]              # [x0, y0, x1, y1]，各值 0~1


class ParsedField(BaseModel):
    """解析出的单个字段。前端据此渲染可编辑表单。"""
    key: str                       # 字段英文 key（写库用）
    label: str                     # 中文显示名
    value: str | float | int | list | None = None
    kind: str = "text"             # text / number / currency / list —— 前端控件类型
    confidence: float = 1.0        # 识别置信度（<0.8 前端高亮提醒复核）
    source: FieldSource | None = None   # 定位信息（可空）


class ParsedDocument(BaseModel):
    """解析出的单份单据。"""
    doc_code: str                  # 单据编号（如 F1 / PI-01）
    type_code: str                 # 8 类之一
    type_label: str                # 中文类型名
    source_filename: str           # 上传的原始文件名
    pdf_file: str | None = None    # 原件 PDF 文件名（/pdf/<file> 预览）
    fields: list[ParsedField]


class ParseResult(BaseModel):
    """解析 Agent 整体返回：任务级信息 + 各单据字段。"""
    suggested_task_code: str
    suggested_borrower: str
    suggested_currency: str
    suggested_amount: float
    # 按借款人名称匹配到的客户（可空；经办人可在前端重新搜索选定）
    suggested_customer_no: str | None = None
    suggested_customer_name: str | None = None
    documents: list[ParsedDocument]


# --- 智能审核（调用对方 review_agent 外部服务，产出需处理项）---
class ReviewEvent(BaseModel):
    """一个「需处理项」= 风险事件 / 人工处理事件 / 执行失败事件。"""
    id: str                         # 事件唯一 ID（= t_review_todo.rule_id 承载）
    event_type: str                 # risk（风险）/ manual（人工处理）/ failure（执行失败）
    title: str
    description: str = ""
    suggestion: str = ""
    dimension: str = ""             # 维度 A~F（可空）
    severity: str = ""              # high / medium / low（可空）
    status: str = "pending"         # pending / accept / keep / ack（审核人处置状态）


class AISession(BaseModel):
    task_code: str
    events: list[ReviewEvent]       # 外部智能审核产出的需处理项
    counts: dict                    # 各类型事件计数 {risk, manual, failure}
    summary: ReviewSummaryOut | None = None


class AIResolveIn(BaseModel):
    pending_id: str                 # = ReviewEvent.id
    kind: str                       # accept（确认无问题）/ keep（保留异常）/ ack（已知悉）
    comment: str = ""               # 审核人回复意见


class AIResolveOut(BaseModel):
    pending_id: str
    kind: str
    new_status: str                 # 处置后该项状态
    counts: dict                    # 最新未处置计数

