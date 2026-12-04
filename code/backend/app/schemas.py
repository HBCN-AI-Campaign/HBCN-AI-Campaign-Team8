"""Pydantic DTO。"""
from datetime import datetime

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from .parsing.facility import FacilitySelection
from .money import TaskMoney


# --- auth ---
class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    display_name: str
    user_id: int = 0          # 当前登录用户 id（前端用于判定任务归属）


# --- customers ---
class CustomerOut(BaseModel):
    """客户主数据对外 DTO。"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    customer_no: str
    name: str


# --- documents ---
class FieldVerificationIn(BaseModel):
    """人工核实层的一条写入请求（建单时与建单后共用同一形状）。"""
    field_key: str
    # 只允许三个值；absent_in_source / masked_in_source 只解除"阻断比对"，不得作为通过依据
    status: Literal["confirmed", "absent_in_source", "masked_in_source"]
    basis_note: str = ""          # 理由可空，但必须留痕
    source_ref: str = ""          # absent_in_source / masked_in_source 必填（规格出处 / 组织方补足来源）


class FieldVerificationOut(FieldVerificationIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    doc_id: int
    actor_id: int
    actor_name: str | None = None
    created_at: datetime
    is_current: bool = True


class DocumentIn(BaseModel):
    doc_code: str
    type_code: str
    fields: dict = {}
    pdf_file: str | None = None       # 上传原件相对路径（/uploads/<批次>/<文件名>）
    field_sources: dict = {}          # {field_key: {page, bbox, method, confidence}}
    field_confidences: dict = {}      # {field_key: confidence(0~1)} 识别准确度（模型自评）
    parse_run_id: str | None = None
    field_confirmations: dict[str, str] = {}
    # Human selection must match server-owned candidate value/source and PDF SHA.
    field_evidence: dict[str, dict] = {}
    # 人工核实层的终态（absent/masked 只能人工设，模型不得设）
    field_verifications: list[FieldVerificationIn] = []


class DocumentOut(DocumentIn):
    model_config = ConfigDict(from_attributes=True)
    id: int
    verification_statuses: dict[str, str] = {}
    field_decisions: dict[str, dict] = {}


# --- tasks ---
class TaskCreate(BaseModel):
    rule_set_id: str = 'disbursement'
    assistant_fill_enabled: bool = False
    privacy_enabled: bool = False
    submission_run_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    # 任务编号由后端自增生成（2026-0001），前端不再传入
    customer_no: str | None = None   # 关联客户号（经办人识别/搜索选定）
    customer_name_zh: str | None = None
    customer_name_en: str | None = None
    association_confirmation_required: bool = True
    borrower: str
    drawdown_currency: str
    # 金额未识别到时可留空；留空后由规则判"无法比较"，不得当成 0
    drawdown_amount: TaskMoney | None = None
    documents: list[DocumentIn] = []
    facility_selection: FacilitySelection | None = None


class TaskAssociationGroupIn(BaseModel):
    payment_doc_id: int = Field(gt=0)
    material_doc_ids: list[int] = Field(default_factory=list)


class TaskAssociationUpdateIn(BaseModel):
    groups: list[TaskAssociationGroupIn]
    confirm: bool = False
    run_review: bool = False


class TaskAssociationModeIn(BaseModel):
    required: bool


class FacilityContextIn(BaseModel):
    documents: list[DocumentIn]
    facility_selection: FacilitySelection | None = None
    borrower: str | None = None
    customer_name_zh: str | None = None
    customer_name_en: str | None = None
    drawdown_currency: str | None = None
    drawdown_amount: TaskMoney | None = None


class TaskOut(BaseModel):
    review_kind: Literal['guarantee', 'general'] = 'general'
    rule_set_id: str = 'disbursement'
    assistant_fill_enabled: bool = False
    privacy_enabled: bool = False
    model_config = ConfigDict(from_attributes=True)
    id: int
    task_code: str
    customer_no: str | None = None         # 客户号
    customer_name: str | None = None       # 客户名称
    customer_name_zh: str | None = None
    customer_name_en: str | None = None
    association_confirmation_required: bool = False
    association_status: str | None = None
    loan_contract_numbers: list[str] = Field(default_factory=list)
    borrower: str
    drawdown_currency: str
    # 金额未提取到时必须能落空：否则一条 NULL 任务会让列表/详情接口整体 500
    drawdown_amount: TaskMoney | None = None
    status: str
    needs_recheck: bool = False            # 字段被编辑后待重新核对
    created_at: datetime | None = None
    review_comment: str | None = None      # 审核人退回补件说明
    supplement_note: str | None = None     # 经办人补件说明
    submitted_by: int | None = None        # 任务创建者（owner）用户 id
    assigned_reviewer_id: int | None = None  # 被指派的终审复核者用户 id（为空=尚未提交终审）
    execution: dict | None = None          # Read-only native queue projection


# --- check results ---
class CheckResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    rule_id: str
    rule_name: str
    rule_no: int = 0          # 规则序号（明细规则表 1~33）
    sub_no: int = 0           # 明细序号（同一规则序号下的子规则序号）
    rule_no_name: str = ""    # 规则序号名称（如「日期」「分支行」）
    rule_no_category: str = ""  # 规则序号所属比对类别（如「核心授信比对」）
    dimension: str
    status: str
    why: str
    suggestion: str
    detail: list = []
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
    execution: dict | None = None


# --- 状态流转（审核人操作）---
class StatusAction(BaseModel):
    comment: str = ""       # 审核意见 / 补件说明（可选）


# --- 提交终审（经办人把任务交给指定复核者） ---
class SubmitReviewIn(BaseModel):
    reviewer_id: int                 # 被指派的终审复核者用户 id
    comment: str = ""                # 提交说明（可选）


# --- 审核人列表（B 类最终结论指定终审人用） ---
class ReviewerOut(BaseModel):
    """可指定的终审审核人（最终结论邮件选收件人用）。"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    display_name: str


# --- 经办人补件 ---
class SupplementFieldUpdate(BaseModel):
    doc_code: str           # 要修改的单据编号
    field_key: str          # 字段键
    value: object = None    # 新值（字符串 / 数字 / 列表等）


class SupplementDocument(DocumentIn):
    replaces_doc_code: str | None = None


class SupplementIn(BaseModel):
    note: str = ""                                   # 补件说明
    field_updates: list[SupplementFieldUpdate] = []  # 字段级补充 / 更正
    added_files: list[str] = []                      # 新补充的文件名（仅登记，便于展示）
    documents: list[SupplementDocument] = []
    input_digest: str | None = None


# --- 字段级编辑（经办人/审核人更正抓取内容）---
class DocFieldUpdate(BaseModel):
    field_key: str          # 字段键
    value: object = None    # 新值（字符串 / 数字 / 列表等）
    source: dict | None = None
    source_sha256: str | None = None
    assistant_session_id: int | None = None
    assistant_message_id: int | None = None
    assistant_expected_present: bool | None = None
    assistant_expected_value: object = None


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


# --- 文件解析 Agent 返回 ---
class FieldSource(BaseModel):
    """字段来源、解析质量及原件 PDF 位置（归一化 bbox，左上角原点）。"""
    page: int | None = None
    bbox: list[float] | None = None  # [x0, y0, x1, y1]，各值 0~1
    method: str | None = None
    confidence: float | None = None


class ParsedField(BaseModel):
    """解析出的单个字段。前端据此渲染可编辑表单。"""
    key: str                       # 字段英文 key（写库用）
    label: str                     # 中文显示名
    value: str | float | int | list | None = None
    kind: str = "text"             # text / number / currency / list —— 前端控件类型
    confidence: float | None = None  # 识别准确度（模型自评；None 多为未识别到值）
    # 两道门，不要合并：0.85 判「这段字认清了没有」（parsing.pipeline → LOW_OCR_SCORE），
    # 0.90 判「这个值能不能不经人工直接采信」（business_review.contracts → verified）。
    # 第八套实测（2026-0005，147 字段）0.90 正好落在干净区与模糊区交界：≥0.90 的 96 条里
    # 94 条 verified、0 条 needs_review；<0.90 的 31 条里 17 条 needs_review、仅 11 条 verified。
    source: FieldSource | None = None   # 定位信息（可空）
    data_type: str = "text"
    status: str = "needs_review"
    required: bool = False
    raw_value: str | None = None
    candidates: list[dict] = []
    issues: list[str] = []
    method: str | None = None
    choices: list[str] = []
    row_results: list[dict] = []


class ParsedDocument(BaseModel):
    """解析出的单份单据。"""
    doc_code: str                  # 单据编号（如 F1 / PI-01）
    type_code: str                 # 8 类之一
    type_label: str                # 中文类型名
    source_filename: str           # 上传的原始文件名
    classification: dict | None = None  # 路由声明及独立内容观察；不覆盖 type_code
    pdf_file: str | None = None    # 上传原件相对路径（/uploads/<批次>/<文件名>）
    fields: list[ParsedField]
    status: str = "needs_review"
    issues: list = []
    page_count: int = 0
    source_sha256: str | None = None
    schema_version: str | None = None
    unresolved_required: list[str] = []
    regional_attempts: list[dict] = []
    structure_attempts: list[dict] = []
    page_diagnostics: list[dict] = Field(default_factory=list)
    field_diagnostics: list[dict] = Field(default_factory=list)


class ParseResult(BaseModel):
    """解析 Agent 整体返回：任务级信息 + 各单据字段。"""
    suggested_task_code: str
    suggested_borrower: str
    suggested_currency: str
    suggested_amount: str | float | None = None
    # 按借款人名称匹配到的客户（可空；经办人可在前端重新搜索选定）
    suggested_customer_no: str | None = None
    suggested_customer_name: str | None = None
    status: str = "needs_review"
    schema_version: str | None = None
    parse_run_id: str | None = None
    documents: list[ParsedDocument]
    facility_context: dict | None = None


class BusinessReviewRunIn(BaseModel):
    rule_ids: list[str] = Field(default_factory=list)
    finding_ids: list[str] = Field(default_factory=list)
    review_mode: Literal['auto', 'affected', 'all'] = 'auto'
    supplemental_info: str = Field(default='', max_length=8000)


class BusinessReviewResolutionIn(BaseModel):
    finding_id: str = Field(min_length=1, max_length=96)
    action: Literal["acknowledge", "approve_exception"]
    reason: str = Field(default="", max_length=2000)


class BusinessReviewAdviceIn(BaseModel):
    finding_id: str = Field(min_length=1, max_length=96)
    question: str = Field(min_length=2, max_length=2000)

