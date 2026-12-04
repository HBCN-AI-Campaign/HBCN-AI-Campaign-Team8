export type Role = 'operator' | 'reviewer'

export interface LoginResp {
  access_token: string
  token_type: string
  role: Role
  display_name: string
  user_id: number
}

export interface TaskOut {
  review_kind?: 'guarantee' | 'general'
  rule_set_id?: string
  assistant_fill_enabled?: boolean
  privacy_enabled?: boolean
  id: number
  task_code: string
  loan_contract_numbers?: string[]
  customer_no?: string | null
  customer_name?: string | null
  customer_name_zh?: string | null
  customer_name_en?: string | null
  association_confirmation_required?: boolean
  association_status?: string | null
  borrower: string
  drawdown_currency: string
  drawdown_amount: string | number | null // 新接口返回十进制字符串；金额未提取到时为 null，不得当成 0
  status: string
  needs_recheck?: boolean // 字段被编辑后待重新核对
  created_at?: string | null
  review_comment?: string | null
  supplement_note?: string | null
  submitted_by?: number | null          // 任务创建者（owner）用户 id
  assigned_reviewer_id?: number | null  // 被指派的终审复核者 id（为空=尚未提交终审）
  execution?: ExecutionInfo | null
}

// --- 终审审核人（B 类最终结论指定收件人） ---
export interface Reviewer {
  id: number
  display_name: string
}

// --- 客户主数据 ---
export interface Customer {
  id: number
  customer_no: string
  name: string
}

// --- 补件（经办人回填） ---
export interface SupplementFieldUpdate {
  doc_code: string
  field_key: string
  value: any
}

export interface SupplementIn {
  documents?: SupplementDocumentInput[]
  note?: string
  field_updates?: SupplementFieldUpdate[]
  added_files?: string[]
  input_digest?: string
}

export interface FieldSource {
  quote?: string // 原文或当前字段读值，仅用于在同一原件页匹配真实文字坐标
  doc_id?: number // 单据主键（编辑字段用）
  doc_code?: string
  type_code?: string
  field_key?: string // 字段键（编辑字段用）
  pdf_file?: string | null
  page?: number | null
  bbox?: number[] | null // [x0, y0, x1, y1] 归一化 0~1
  method?: string | null
  confidence?: number | null
}

export interface DocumentOut {
  id: number
  doc_code: string
  type_code: string
  fields: Record<string, any>
  pdf_file?: string | null
field_sources?: Record<string, FieldSource>
  field_confidences?: Record<string, number>
  // 人工核实层（追加式：最新一条为当前有效态）；机器回执 `_parsing` 不受影响
  field_verifications?: FieldVerificationInput[]
  /** New parser/verification projection; older tasks omit these fields. */
  field_decisions?: Record<string, {
    value?: unknown
    working_value?: unknown
    value_origin?: 'code' | 'ai' | 'human' | 'unknown'
    reason?: string | null
    confidence?: number | null
    reminder?: string | string[] | null
    evidence_refs?: unknown[]
    suggested_value?: unknown
    effective_value?: unknown
    verification_status?: string
    candidate?: unknown
    evidence?: unknown
    scope?: unknown
    revision?: number
    source?: FieldSource | null
    source_sha256?: string | null
  }>
  verification_statuses?: Record<string, string>
  field_evidence?: Record<string, {
    source_sha256?: string
    source?: FieldSource | null
  }>
}

// 人工核实终态：只允许三种；absent/masked 只解除"阻断比对"，不得作为通过依据
export type FieldVerificationStatus = 'confirmed' | 'absent_in_source' | 'masked_in_source'

export interface FieldVerificationInput {
  field_key: string
  status: FieldVerificationStatus
  basis_note?: string
  source_ref?: string
}

export interface FieldVerificationRecord extends FieldVerificationInput {
  id: number
  doc_id: number
  actor_id: number
  actor_name?: string | null
  created_at: string
}

export interface TaskDetail extends TaskOut {
  documents: DocumentOut[]
  result_counts: Record<string, number>
}

export interface RefreshParsingResponse {
  status: 'changed' | 'noop' | 'queued'
  execution?: ExecutionInfo | null
  changed: boolean
  task_code: string
  task_id: number
  review_run_id?: number | null
  decision_model?: { status?: string; reason?: string | null; [key: string]: unknown }
  task: TaskDetail
  changed_documents?: string[]
  decision_refresh?: Record<string, unknown>
  field_resolution?: Record<string, unknown> | null
}

export type CheckStatus = 'pass' | 'fail' | 'warn' | 'skip'

export interface CheckResult {
  rule_id: string
  rule_name: string
  rule_no: number       // 规则序号（明细规则表 1~33），0 表示未归入序号
  sub_no: number        // 明细序号（同一规则序号下的子规则序号）
  rule_no_name?: string    // 规则序号名称（如「日期」「分支行」）
  rule_no_category?: string  // 规则序号所属比对类别
  dimension: string
  status: CheckStatus
  why: string
  suggestion: string
  // [label, value, flag] 或 [label, value, flag, source]
  detail: (string | FieldSource | null)[][]
  short_name?: string   // 比对字段短名（= 字段1名字）
  rule_text?: string    // 比对规则短说明
  doc1_type?: string    // 文件1 类型 code
  doc2_type?: string    // 文件2 类型 code（单方校验为空）
}

export type BusinessFindingStatus = 'pass' | 'fail' | 'needs_review' | 'not_applicable'

export interface BusinessReviewResolution {
  action: 'acknowledge' | 'approve_exception'
  reason: string
  actor_id: number
  actor_name: string
  recorded_at: string
}

export interface BusinessReviewFinding {
  subject_id?: string
  subject_label?: string
  subject_scope?: { id?: string; name?: string; label?: string; document_ids?: number[] }
  document_ids?: number[]
  data_dependency_receipts?: unknown
  pending_review?: boolean
  supplemental_info?: string
  rule_revision?: { rule_id: string; version: number; description: string; ai_prompt: string; [key: string]: unknown }
  finding_id: string
  tier: string
  rule_id: string
  rule_name: string
  dimension: string
  status: BusinessFindingStatus
  raw_status: string
  requires_resolution: boolean
  resolution_review_required?: boolean
  completion_blocked_reason?: string | null
  resolution_blocked_reason?: string | null
  why: string
  suggestion: string
  reason?: string | null
  confidence?: number | null
  reminder?: string | string[] | null
  evidence_refs?: unknown[]
  route?: string | null
  model_trace?: unknown
  rule_result_before_c1?: unknown
  c1_review?: {
    status: BusinessFindingStatus; reason?: string | null; why?: string | null
    analysis_diagnostics?: { code: string; message: string }[]
    trace?: { analysis_issue?: string; [key: string]: unknown }[]
    [key: string]: unknown
  } | null
  hard_rule_difference?: unknown
  evidence: unknown[]
  resolution?: BusinessReviewResolution | null
  business_conflict?: string
  candidate_reference?: { status: 'unverified'; why: string; notice: string; evidence: unknown[] }
  risk_level?: 'high' | 'medium' | 'low' | null
  risk_reason?: string | null
  related_fields?: { doc_id: number; field_key: string }[]
}

export interface BusinessReviewAdvisory {
  status: 'available' | 'unavailable'
  answer?: string | null
  full_answer?: string | null
  answer_source?: 'ai' | 'system_finding' | string | null
  citations: { id?: string; label?: string; source?: string; page?: number; detail?: string }[]
  created_at?: string
}

export interface BusinessReviewVersion {
  schema: 'business-review-version/1'
  status: 'recorded' | 'not_run'
  task_code: string
  run_id: number | null
  input_hash: string | null
  rule_snapshot_status: 'recorded' | 'not_recorded' | 'invalid'
  rule_snapshot_hash: string | null
  binding_hash: string | null
}

export interface BusinessReviewRun {
  updated_rule_ids?: string[]
  review_summary?: unknown
  run_id?: number
  task_code?: string
  retryable?: boolean | null
  execution?: ExecutionInfo | null
  status: 'not_run' | 'needs_review' | 'ready_for_approval'
  is_current: boolean
  input_hash?: string
  review_version?: BusinessReviewVersion | null
  /** Current task snapshot, distinct from the stored review's input_hash. */
  current_input_digest?: string
  current_supplement_digest?: string
  created_at?: string
  findings: BusinessReviewFinding[]
  decision_model: {
    status: 'configured' | 'not_configured' | 'completed' | 'partial' | 'awaiting_review' | 'no_eligible_nodes' | string
    reason?: string | null
    threshold: number
    version?: string | null
    executed_nodes?: number
    decided_nodes?: number
    provisional_nodes?: number
    unknown_nodes?: number
    executed_node_ids?: string[]
    decided_node_ids?: string[]
    unknown_node_ids?: string[]
    runs?: unknown[]
    calls?: unknown[]
    rule_settings_snapshot?: { status: 'recorded' | 'not_recorded'; snapshot_hash: string | null } | null
    field_resolution?: { errors?: Record<string, unknown>[]; [key: string]: unknown } | null
    skipped?: { rule_id?: string; code?: string; reason: string }[]
    transaction_groups?: { unassigned_document_ids?: number[] }
  }
  advisories: Record<string, BusinessReviewAdvisory>
}

export interface BusinessReviewAdviceOut {
  status: 'available' | 'unavailable'
  finding_id: string
  answer?: string | null
  full_answer?: string | null
  answer_source?: 'ai' | 'system_finding' | string | null
  citations: BusinessReviewAdvisory['citations']
}

export interface RunSummary {
  task_code: string
  counts: Record<string, number>
  results: CheckResult[]
  execution?: ExecutionInfo | null
}

export interface DashboardStats {
  total_tasks: number
  pending: number
  ai_reviewing: number
  to_recheck: number
  need_supplement: number
  completed: number
}

// --- 文件解析 Agent ---
export interface ParsedRowResult {
  value: Record<string, unknown> | null
  status: 'accepted' | 'needs_review' | 'conflict'
  issues: string[]
  cells: Record<string, {
    value: unknown
    raw_value?: string
    issues: string[]
    sources: { block_id: string; page: number; bbox: number[]; text: string; method: string; score: number }[]
  }>
}

export type AbsenceKind = 'not_present' | 'low_ocr_score' | 'obscured' | 'ocr_unreadable' | 'visual_unverified' | 'unknown'

export interface ParsedField {
  key: string
  label: string
  value: string | number | string[] | Record<string, unknown>[] | null
  kind: 'text' | 'number' | 'currency' | 'list' | 'json'
  confidence: number
  value_origin?: 'code' | 'ai' | 'human' | 'unknown'
  reason?: string | null
  reminder?: string | string[] | null
  evidence_refs?: unknown[]
  // 坐标可能缺失（识别不到位置时页面提示"无法定位"），与 FieldSource 保持同样的可空口径
  source?: Pick<FieldSource, 'page' | 'bbox'> | null
  status?: 'accepted' | 'missing' | 'needs_review' | 'conflict'
  absence_kind?: AbsenceKind | null
  required?: boolean
  candidates?: ParsedCandidate[]
  raw_value?: string | null
  machine_value?: ParsedField["value"]
  suggested_value?: ParsedField["value"]
  effective_value?: ParsedField["value"]
  verification_status?: string
  /** 采信依据：auto_basic_field = 基础字段按规则直接采信（非人工确认），仍可修改 */
  adoption_basis?: string | null
  choices?: string[]
  confirmation_reason?: string
  row_results?: ParsedRowResult[]
  issues?: string[]
  margin_blocks?: { block_id: string; page: number; bbox: number[]; text: string }[]
  term_facts?: { schema_version: string; facilities: FacilityTermApplication[] }
}

export interface ParsedDocument {
  doc_code: string
  type_code: string
  type_label: string
  source_filename: string
  pdf_file?: string | null
  fields: ParsedField[]
  status?: string
  issues?: unknown[]
  page_count?: number
  page_diagnostics?: { block_count: number; recognized_character_count: number; error_codes: string[] }[]
  classification?: { method: 'operator_selected'; type_code: string; reason: string; selected_by: number; selected_at: string }
}

export interface DocumentTypeSelection {
  type_code: string | null
  reason: string
}

export interface ParseResult {
  review_config?: { rule_set_id?: string; assistant_fill_enabled?: boolean; privacy_enabled?: boolean }

  task_code?: string
  create_task?: boolean
  suggested_task_code: string
  suggested_borrower: string
  suggested_currency: string
  suggested_amount: string | number | null
  suggested_customer_no?: string | null
  suggested_customer_name?: string | null
  documents: ParsedDocument[]
  parse_run_id?: string
  status?: string
  facility_context?: FacilityContext | null
}

export interface FacilitySelection {
  borrower_id: string
  allocation_id: string
  reason: string
}

export interface FacilityRecord extends Omit<ParsedRowResult, 'status'> {
  status: ParsedRowResult['status'] | 'confirmed'
  id: string
  doc_code: string
  field_key: string
  row_index: number
  borrower_ids?: string[]
}

export interface FacilityContext {
  status: 'ready' | 'needs_review'
  issues: { code: string; message: string }[]
  request: Record<string, { value: string | null; doc_code: string; source?: { page: number; bbox: number[] } | null }>
  borrowers: FacilityRecord[]
  allocations: FacilityRecord[]
  selected_borrower_id: string | null
  selected_allocation_id: string | null
  association_method: string | null
  nominal_limit: { amount: string; currency: string; facility_name: string; doc_code: string } | null
  comparison: 'within_nominal_limit' | 'exceeds_nominal_limit' | null
  available_balance: null
  selection?: FacilitySelection | null
  confirmed_by?: number | null
  confirmed_at?: string | null
  term_application?: FacilityTermApplication | null
}

export interface TermPeriod { count: number; unit: 'days' | 'months' }
export interface TermFact<T> {
  status: 'accepted' | 'needs_review'
  value: T | null
  issues: string[]
  clause_heading: string | null
  evidence: ParsedRowResult['cells']
}
export interface FacilityTermApplication {
  schema_version?: string
  doc_code?: string
  facility_name: string
  schedule_name?: string
  scope_method?: string
  status: 'accepted' | 'needs_review'
  issues: string[]
  facts: {
    permitted_currencies?: TermFact<{ currencies: string[]; aggregate_limit_currency: string | null; aggregate_limit_condition: string }>
    loan_tenor?: TermFact<{ standard_periods: TermPeriod[]; other_period_requires_lender_agreement: boolean | null;
      absolute_maximum: TermPeriod | null; maximum_includes_extensions_and_rollovers: boolean | null;
      maximum_scope: 'each_loan' | 'each_utilization' | 'each_draft'; instrument_maxima: Record<string, TermPeriod> }>
    purpose?: TermFact<{ clause_text: string }>
    interest?: TermFact<{ clause_text: string }>
    default_interest?: TermFact<{ clause_text: string }>
  }
  date_span?: { status: 'needs_review'; elapsed_days: number | null; drawdown_date?: string; maturity_date?: string; issue: string }
}

// --- 创建任务入参 ---
export interface DocumentIn {
  doc_code: string
  type_code: string
  fields: Record<string, any>
  pdf_file?: string | null
  field_sources?: Record<string, { page?: number | null; bbox?: number[] | null; method?: string | null; confidence?: number | null } | null | undefined>
  parse_run_id?: string
  field_confirmations?: Record<string, string | undefined>
}

export interface TaskCreate {
  rule_set_id?: string
  assistant_fill_enabled?: boolean
  privacy_enabled?: boolean
  submission_run_id?: string
  // 任务编号由后端自增生成，前端不再传入
  customer_no?: string | null
  customer_name_zh?: string | null
  customer_name_en?: string | null
  association_confirmation_required?: boolean
  borrower: string
  drawdown_currency: string
  // 金额未识别到时可留空：后端按"无法比较"处理，不得当成 0，也不阻断创建
  drawdown_amount: string | null
  documents: DocumentIn[]
  facility_selection?: FacilitySelection | null
}

export interface TaskAssociationGroup {
  scope_id: string
  payment_doc_id: number
  payment_doc_code: string
  material_doc_ids: number[]
  relations: Array<Record<string, unknown>>
  reason?: string
}

export interface TaskAssociationOut {
  task_code: string
  required: boolean
  status: 'not_required' | 'queued' | 'awaiting_confirmation' | 'confirmed' | 'saved' | 'reviewing' | 'failed'
  confirmed: boolean
  groups: TaskAssociationGroup[]
  materials: Array<{ doc_id: number; doc_code: string; type_code: string; label: string; search_text?: string; fields: Record<string, unknown> }>
  unassigned_document_ids: number[]
  events?: Array<Record<string, unknown>>
}

export interface TaskAssociationUpdate {
  run_review?: boolean
  groups: Array<{ payment_doc_id: number; material_doc_ids: number[] }>
  confirm?: boolean
}

export interface ParsedCandidate {
  verification?: string
  pixel_evidence?: Record<string, unknown> | null
  reason?: string
  value?: unknown
  normalized_value?: unknown
  raw_value?: string | null
  method?: string
  issues?: string[]
  superseded?: boolean
  visual_state?: string
}

export interface ParseRunStatus {
  run_id?: string
  state: ParseRunState
  progress?: ParseRunProgress
  result?: ParseResult | null
  error?: string | null
  error_detail?: string | Record<string, unknown> | null
  /** 后端给出的人类可读失败原因（如「OCR 服务未返回文字」），优先于 error_detail 展示 */
  detail?: string | null
  create_task?: boolean
  task_code?: string | null
  task_state?: 'queued' | 'running' | 'completed' | 'failed' | 'interrupted' | null
  execution?: ExecutionInfo | null
  task_execution?: ExecutionInfo | null
  task_error?: string | null
  task_error_code?: string | null
}

/** Read-only projection of the backend's persistent queue record. */
export interface ExecutionProgressItem {
  id: string
  label: string
  materials?: string[]
}

export interface ExecutionProgressInfo {
  phase: string
  label: string
  started_at: string
  updated_at: string
  total?: number
  completed?: number
  active?: ExecutionProgressItem[]
  last_completed?: ExecutionProgressItem
}

export interface ExecutionInfo {
  id: string
  job_id: number | null
  stage: 'parse' | 'submit' | 'review' | 'refresh'
  status: ParseRunState
  attempts: number
  retryable: boolean
  detail?: string | null
  recovery_pending?: boolean
  native_status?: string | null
  last_heartbeat?: string | null
  progress?: ExecutionProgressInfo | null
}

export interface ParseRunSummary extends Omit<ParseRunStatus, 'result'> {
  id: string
  filenames: string[]
  created_at?: string | null
  updated_at?: string | null
}

export interface ParseRunProgress {
  stage?: string
  filename?: string
  page?: number
  total_pages?: number
}

export type ParseRunState = 'queued' | 'running' | 'completed' | 'failed' | 'interrupted'

export interface SupplementDocumentInput extends DocumentIn { replaces_doc_code?: string | null }
