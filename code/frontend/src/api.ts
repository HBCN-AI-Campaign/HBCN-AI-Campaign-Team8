import axios, { type AxiosRequestConfig } from 'axios'
import { appBase } from '@/deployment'
import { parseRunErrorText, parsingProgressText } from '@/parsing/progress'
import { message as staticMessage } from 'antd'
import type { MessageInstance } from 'antd/es/message/interface'
import { useAuthStore } from '@/stores/auth'
import type {
  CheckResult,
  Customer,
  DashboardStats,
  LoginResp,
  ParseResult,
  ParseRunStatus,
  ParseRunSummary,
  DocumentTypeSelection,
  RunSummary,
  TaskCreate,
  TaskDetail,
  RefreshParsingResponse,
  TaskOut,
  SupplementIn,
  Reviewer,
  BusinessReviewAdviceOut,
  BusinessReviewRun,
  ExecutionInfo,
  FieldSource,
} from '@/types'

export interface BusinessCase {
  case_id: number
  title: string
  focus: string
  task_code: string
  document_count: number
  status: 'ready' | 'unavailable'
  reason: string
  task_status?: string
  error_code?: string | null
}

// 本机真实材料套：后端只下发可用性，不下发目录布局
export interface MaterialSetInfo {
  case_code: string
  title: string
  focus: string
  expected_documents: number
  available: boolean
  reason: string
  document_count?: number
  document_types?: string[]
}

export interface MaterialSetsResponse {
  configured: boolean
  reason: string
  sets: MaterialSetInfo[]
}

// 单份原件：filename 参与后端类型推断与解析回执，必须原样使用
export interface MaterialDocumentInfo {
  index: number
  filename: string
  type_code: string
}

export interface MaterialDocumentsResponse {
  case_code: string
  focus: string
  documents: MaterialDocumentInfo[]
}

// Demo services may be slow: an elapsed browser timer is not a server failure.
// Keep the actual response/error and existing request cancellation as authority.
export const http = axios.create({ baseURL: appBase, timeout: 0 })
// Axios uses zero to wait for completion without an elapsed-time cutoff.
const BUSINESS_PROCESSING_TIMEOUT_MS = 0

// 由 App 注入的导航回调（替代 Vue 的 router.push）——避免在非组件环境直接依赖 react-router
let navigate: ((path: string) => void) | null = null
export function bindNavigate(fn: (path: string) => void) {
  navigate = fn
}

// 由 <App> 注入的 message 实例（antd v5 推荐：静态 message 无法消费主题 context）
let message: MessageInstance = staticMessage
export function bindMessage(instance: MessageInstance) {
  message = instance
}


async function pollParsingRun(
  runId: string,
  onProgress?: (text: string) => void,
  signal?: AbortSignal,
): Promise<ParseResult> {
  if (!/^[a-f0-9]{32}$/.test(runId)) throw new Error('解析编号格式不正确')
  const token = useAuthStore.getState().token
  const checkSession = () => {
    if (signal?.aborted || useAuthStore.getState().token !== token) {
      throw Object.assign(new Error('已停止等待解析；后台处理不受影响'), { code: 'ERR_CANCELED' })
    }
  }
  while (true) {
    checkSession()
    const path = `/api/parsing/runs/${runId}`
    const { data: run } = signal
      ? await http.get<ParseRunStatus>(path, { signal })
      : await http.get<ParseRunStatus>(path)
    checkSession()
    onProgress?.(parsingProgressText(run))
    if (run.state === 'completed' && run.result) return {
      ...run.result,
      ...(run.task_code ? { task_code: run.task_code } : {}),
      ...(run.create_task ? { create_task: true } : {}),
    }
    if (run.state === 'failed' || run.state === 'interrupted') {
      const reason = parseRunErrorText(run)
      const detail = run.state === 'interrupted'
        ? `解析已中断${reason ? `：${reason}` : ''}。请查看处理记录。`
        : reason
          ? `这批材料没有完成解析：${reason}。请查看处理记录及可用操作。`
          : '这批材料没有完成解析，请查看处理记录及可用操作。'
      throw new Error(detail)
    }
    await new Promise((resolve) => window.setTimeout(resolve, 1500))
  }
}

// 请求拦截：注入 Bearer token
http.interceptors.request.use((config) => {
  const { token } = useAuthStore.getState()
  ;(config as typeof config & { sessionToken?: string }).sessionToken = token
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

function apiErrorText(detail: unknown): string | null {
  if (typeof detail === 'string') return detail.trim() || null
  if (Array.isArray(detail)) {
    const messages = detail.map(item => item && typeof item === 'object' && 'msg' in item
      && typeof item.msg === 'string' ? item.msg.trim() : '').filter(Boolean)
    return messages.join('；') || null
  }
  if (detail && typeof detail === 'object' && 'message' in detail && typeof detail.message === 'string') {
    return detail.message.trim() || null
  }
  return null
}

// Share the server's structured reason with inline errors as well as toasts.
export function apiErrorMessage(error: unknown, fallback = '请求未完成，请刷新状态后再操作'): string {
  if (axios.isAxiosError(error)) {
    if (error.response?.status === 401) return error.config?.url?.split('?')[0] === '/api/auth/login'
      ? '用户名或密码错误，请使用本环境分配的账号和密码' : '登录已过期，请重新登录'
    const detail = apiErrorText(error.response?.data?.detail)
    if (detail) return detail
    if (error.response?.status === 403) return '没有权限执行该操作'
    if (['ECONNABORTED', 'ETIMEDOUT'].includes(error.code ?? '')) {
      return '等待服务器响应超时，尚不能确认操作结果；请先刷新状态，避免重复提交。'
    }
    if (!error.response) return '无法连接服务器，尚不能确认操作结果；请检查网络并刷新状态。'
    return `请求未完成（HTTP ${error.response.status}），请刷新状态后再操作。`
  }
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

// 响应拦截：统一错误处理
http.interceptors.response.use(
  (resp) => resp,
  (error) => {
    if (error.code === 'ERR_CANCELED' || error.name === 'CanceledError') return Promise.reject(error)
    if (typeof error.config?.sessionToken === 'string'
      && error.config.sessionToken !== useAuthStore.getState().token) return Promise.reject(error)
    const status = error.response?.status
    if (status === 401) {
      if (error.config?.url?.split('?')[0] === '/api/auth/login') {
        message.error('用户名或密码错误，请使用本环境分配的账号和密码')
        return Promise.reject(error)
      }
      useAuthStore.getState().logout()
      navigate?.('/login')
      message.error('登录已过期，请重新登录')
    } else if (status === 403) {
      message.error(apiErrorMessage(error))
    } else if (!error.config?.silentError) {
      message.error(apiErrorMessage(error))
    }
    return Promise.reject(error)
  },
)

export const api = {
  async verifyDocumentFields(code: string, docId: number, items: { field_key: string; status: 'confirmed' | 'absent_in_source' | 'masked_in_source'; basis_note: string; source_ref: string }[]): Promise<TaskDetail> {
    const { data } = await http.post<TaskDetail>(`/api/tasks/${encodeURIComponent(code)}/documents/${docId}/field-verifications`, items, { timeout: BUSINESS_PROCESSING_TIMEOUT_MS })
    return data
  },
  async login(username: string, password: string, signal?: AbortSignal): Promise<LoginResp> {
    const form = new URLSearchParams()
    form.append('username', username)
    form.append('password', password)
    const { data } = await http.post<LoginResp>('/api/auth/login', form, { signal })
    return data
  },

  async dashboard(): Promise<DashboardStats> {
    const { data } = await http.get<DashboardStats>('/api/tasks/dashboard')
    return data
  },

  async listTasks(mine = false, customerNo?: string, options?: { silent?: boolean }): Promise<TaskOut[]> {
    const params: Record<string, unknown> = { mine }
    if (customerNo) params.customer_no = customerNo
    const config: AxiosRequestConfig & { silentError?: boolean } = { params, silentError: options?.silent }
    const { data } = await http.get<TaskOut[]>('/api/tasks', config)
    return data
  },

  // 客户搜索（按客户号 / 名称模糊）——创建任务、筛选均用
  async searchCustomers(q = '', limit = 20): Promise<Customer[]> {
    const { data } = await http.get<Customer[]>('/api/customers', {
      params: { q, limit },
    })
    return data
  },

  async taskDetail(code: string): Promise<TaskDetail> {
    const { data } = await http.get<TaskDetail>(`/api/tasks/${encodeURIComponent(code)}`)
    return data
  },

  async compareReviewHistory(code: string, before: number, after: number): Promise<{ before_run_id: number; after_run_id: number; changes: { finding_id: string; rule_id: string; subject_id?: string | null; kind: 'added'|'removed'|'changed'; fields?: Record<string, {before: unknown; after: unknown}> }[]; unmatched_before: number; unmatched_after: number; scope: string }> {
    const { data } = await http.get(`/api/tasks/${encodeURIComponent(code)}/business-review/history/compare`, { params: { before, after } })
    return data
  },
  async reviewHistory(code: string): Promise<{ runs: { id: number; created_at: string; status: string; input_hash: string }[]; scope: string }> {
    const { data } = await http.get(`/api/tasks/${encodeURIComponent(code)}/business-review/history`)
    return data
  },
  async downloadGuaranteeReviewExcel(code: string): Promise<void> {
    const { data, headers } = await http.get<Blob>(`/api/tasks/${encodeURIComponent(code)}/guarantee-review.xlsx`, { responseType: 'blob', timeout: 0 })
    if (!data.size || !String(headers['content-type']).includes('spreadsheetml.sheet')) throw new Error('接口未返回担保审核清单 Excel。')
    const url = URL.createObjectURL(data); const link = document.createElement('a'); link.href = url; link.download = `担保审核清单-${code}.xlsx`; document.body.appendChild(link); link.click(); link.remove(); window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  },

  async assistantAdoptionCapability(code: string): Promise<boolean> {
    const { data } = await http.get<{ assistant_field_audit?: string }>(`/api/tasks/${encodeURIComponent(code)}/assistant-adoption-capability`)
    return data.assistant_field_audit === '1'
  },

  async refreshParsing(code: string, options?: { documentId?: number }): Promise<RefreshParsingResponse> {
    const { data } = await http.post<RefreshParsingResponse>(
      `/api/tasks/${encodeURIComponent(code)}/refresh-parsing`,
      {},
      { params: { ...(options?.documentId != null ? { document_id: options.documentId } : {}) }, timeout: BUSINESS_PROCESSING_TIMEOUT_MS },
    )
    return data
  },

  // 更正单据字段抓取值（经办人/审核人皆可）→ 返回最新任务详情（含 needs_recheck）
  async updateDocFields(
    code: string,
    docId: number,
    updates: { field_key: string; value: unknown; source?: FieldSource | null; source_sha256?: string | null; assistant_session_id?: number; assistant_message_id?: number; assistant_expected_present?: boolean; assistant_expected_value?: unknown }[],
  ): Promise<TaskDetail> {
    const { data } = await http.patch<TaskDetail>(
      `/api/tasks/${encodeURIComponent(code)}/documents/${docId}/fields`,
      { updates },
      { timeout: BUSINESS_PROCESSING_TIMEOUT_MS },
    )
    return data
  },

  async runChecks(code: string): Promise<RunSummary> {
    const { data } = await http.post<RunSummary>(`/api/tasks/${encodeURIComponent(code)}/run`, {}, { timeout: BUSINESS_PROCESSING_TIMEOUT_MS })
    return data
  },

  async getResults(code: string): Promise<CheckResult[]> {
    const { data } = await http.get<CheckResult[]>(
      `/api/tasks/${encodeURIComponent(code)}/results`,
    )
    return data
  },

  async startParseRun(files: File[], documentTypes?: DocumentTypeSelection[]): Promise<{ run_id: string; state: 'queued' }> {
    const form = new FormData()
    files.forEach((f) => form.append('files', f))
    if (documentTypes) form.append('document_types', JSON.stringify(documentTypes))
    const { data } = await http.post<{ run_id: string; state: 'queued' }>('/api/parsing/runs', form, {
      timeout: BUSINESS_PROCESSING_TIMEOUT_MS,
    })
    return data
  },

  async getParseRun(runId: string): Promise<ParseRunStatus> {
    const { data } = await http.get<ParseRunStatus>(`/api/parsing/runs/${encodeURIComponent(runId)}`)
    return data
  },

  async submitTaskFiles(files: File[], uploadId?: string, caseInput?: {
    customer_no: string; customer_name_zh: string; customer_name_en: string; association_confirmation_required: boolean
    rule_set_id?: string; assistant_fill_enabled?: boolean; privacy_enabled?: boolean
  }, documentTypes?: DocumentTypeSelection[]): Promise<{ run_id: string; state: ParseRunStatus['state']; task_code?: string | null }> {
    const form = new FormData()
    files.forEach(file => form.append('files', file))
    form.append('create_task', 'true')
    if (documentTypes) form.append('document_types', JSON.stringify(documentTypes))
    if (uploadId) form.append('upload_id', uploadId)
    if (caseInput) {
      form.append('customer_no', caseInput.customer_no)
      form.append('customer_name_zh', caseInput.customer_name_zh)
      form.append('customer_name_en', caseInput.customer_name_en)
      form.append('association_confirmation_required', String(caseInput.association_confirmation_required))
      if (caseInput.rule_set_id) form.append('rule_set_id', caseInput.rule_set_id)
      if (caseInput.assistant_fill_enabled !== undefined) form.append('assistant_fill_enabled', String(caseInput.assistant_fill_enabled))
      if (caseInput.privacy_enabled !== undefined) form.append('privacy_enabled', String(caseInput.privacy_enabled))
    }
    const { data } = await http.post<{ run_id: string; state: ParseRunStatus['state']; task_code?: string | null }>('/api/parsing/runs', form, { timeout: BUSINESS_PROCESSING_TIMEOUT_MS })
    return data
  },

  async listParseRuns(options?: { silent?: boolean }): Promise<ParseRunSummary[]> {
    const config: AxiosRequestConfig & { silentError?: boolean } = { silentError: options?.silent }
    const { data } = await http.get<ParseRunSummary[]>('/api/parsing/runs', config)
    return data
  },

  async continueParseTask(runId: string): Promise<{ run_id: string; task_code?: string | null; task_state?: string | null }> {
    const { data } = await http.post(`/api/parsing/runs/${encodeURIComponent(runId)}/task`, {}, { timeout: BUSINESS_PROCESSING_TIMEOUT_MS })
    return data
  },

  async resumeParseRun(runId: string, onProgress?: (text: string) => void, signal?: AbortSignal): Promise<ParseResult> {
    return pollParsingRun(runId, onProgress, signal)
  },

  async parseFiles(
    files: File[],
    onProgress?: (text: string) => void,
    onStarted?: (runId: string) => void,
    documentTypes?: DocumentTypeSelection[],
    signal?: AbortSignal,
  ): Promise<ParseResult> {
    const started = await api.startParseRun(files, documentTypes)
    onStarted?.(started.run_id)
    const result = await pollParsingRun(started.run_id, onProgress, signal)
    // Match positions, not filenames: two uploads may have the same name.
    if (documentTypes?.some(selection => !!selection.type_code) && (
      result.documents.length !== files.length || documentTypes.some((selection, index) => {
        if (!selection.type_code) return false // Unselected files retain automatic classification.
        const document = result.documents[index]
        return !document || document.source_filename !== files[index]?.name
          || document.type_code !== selection.type_code
          || document.classification?.method !== 'operator_selected'
          || document.classification.type_code !== selection.type_code
      })
    )) {
      throw new Error('服务器未按本次文件类别选择完成识别')
    }
    return result
  },

  // 本机真实材料套清单（未配置目录时 configured=false，绝不回退到仓库示例 PDF）
  async materialSets(): Promise<MaterialSetsResponse> {
    const { data } = await http.get<MaterialSetsResponse>('/api/materials/sets')
    return data
  },

  async materialDocuments(code: string): Promise<MaterialDocumentsResponse> {
    const { data } = await http.get<MaterialDocumentsResponse>(
      `/api/materials/sets/${encodeURIComponent(code)}/documents`,
    )
    return data
  },

  async materialDocumentBlob(code: string, index: number): Promise<Blob> {
    const { data } = await http.get<Blob>(
      `/api/materials/sets/${encodeURIComponent(code)}/documents/${index}`,
      { responseType: 'blob' },
    )
    return data
  },

  // 经办人确认无误 → 写库创建任务
  async createTask(payload: TaskCreate): Promise<TaskOut> {
    const { data } = await http.post<TaskOut>('/api/tasks', payload, { timeout: BUSINESS_PROCESSING_TIMEOUT_MS })
    return data
  },

  // 审核人退回，催促经办人补件
  async returnTask(code: string, comment = ''): Promise<TaskOut> {
    const { data } = await http.post<TaskOut>(
      `/api/tasks/${encodeURIComponent(code)}/return`, { comment },
    )
    return data
  },

  // 终审审核人列表（B 类最终结论指定收件人用）
  async listReviewers(): Promise<Reviewer[]> {
    const { data } = await http.get<Reviewer[]>('/api/tasks/reviewers')
    return data
  },

  // 经办人把任务提交给指定复核者终审
  async submitReview(code: string, reviewerId: number, comment = ''): Promise<TaskOut> {
    const { data } = await http.post<TaskOut>(
      `/api/tasks/${encodeURIComponent(code)}/submit-review`,
      { reviewer_id: reviewerId, comment },
    )
    return data
  },

  // 审核人确认通过，归档
  async completeTask(code: string, comment = ''): Promise<TaskOut> {
    const { data } = await http.post<TaskOut>(
      `/api/tasks/${encodeURIComponent(code)}/complete`, { comment },
    )
    return data
  },

  async businessCases(signal?: AbortSignal): Promise<BusinessCase[]> {
    const { data } = await http.get<BusinessCase[]>('/api/tasks/cases', { signal })
    return data
  },

  async executionProgress(code: string): Promise<ExecutionInfo | null> {
    const config: AxiosRequestConfig & { silentError?: boolean } = { silentError: true }
    const { data } = await http.get<ExecutionInfo | null>(
      `/api/tasks/${encodeURIComponent(code)}/execution-progress`, config,
    )
    return data
  },

  async businessReview(code: string, options?: { silent?: boolean }): Promise<BusinessReviewRun> {
    const config: AxiosRequestConfig & { silentError?: boolean } = {
      silentError: options?.silent, timeout: BUSINESS_PROCESSING_TIMEOUT_MS,
    }
    const { data } = await http.get<BusinessReviewRun>(
      `/api/tasks/${encodeURIComponent(code)}/business-review`,
      config,
    )
    return data
  },

  async downloadBusinessReviewReport(code: string): Promise<Blob> {
    const { data } = await http.get<Blob>(
      `/api/tasks/${encodeURIComponent(code)}/business-review/report`,
      { responseType: 'blob', timeout: BUSINESS_PROCESSING_TIMEOUT_MS },
    )
    return data
  },

  async downloadBusinessReviewProcessReport(code: string, options?: { silent?: boolean; signal?: AbortSignal }): Promise<Blob> {
    const config: AxiosRequestConfig & { silentError?: boolean } = {
      responseType: 'blob', silentError: options?.silent, timeout: BUSINESS_PROCESSING_TIMEOUT_MS,
      signal: options?.signal,
    }
    const { data } = await http.get<Blob>(
      `/api/tasks/${encodeURIComponent(code)}/business-review/process-report`,
      config,
    )
    return data
  },

  async runBusinessReview(code: string, ruleIds?: string[], findingIds?: string[], options?: {
    review_mode?: 'affected' | 'all'; supplemental_info?: string
  }): Promise<BusinessReviewRun> {
    const { data } = await http.post<BusinessReviewRun>(
      `/api/tasks/${encodeURIComponent(code)}/business-review/run`,
      { ...(findingIds?.length ? { finding_ids: findingIds } : ruleIds?.length ? { rule_ids: ruleIds } : {}), ...options },
      { timeout: BUSINESS_PROCESSING_TIMEOUT_MS },
    )
    return data
  },

  async resolveBusinessReview(
    code: string,
    findingId: string,
    action: 'acknowledge' | 'approve_exception',
    reason: string,
  ): Promise<BusinessReviewRun> {
    const { data } = await http.post<BusinessReviewRun>(
      `/api/tasks/${encodeURIComponent(code)}/business-review/resolve`,
      { finding_id: findingId, action, reason },
    )
    return data
  },

  async businessReviewAdvice(
    code: string,
    findingId: string,
    question: string,
  ): Promise<BusinessReviewAdviceOut> {
    const { data } = await http.post<BusinessReviewAdviceOut>(
      `/api/tasks/${encodeURIComponent(code)}/business-review/advice`,
      { finding_id: findingId, question },
      { timeout: BUSINESS_PROCESSING_TIMEOUT_MS },
    )
    return data
  },

  // 经办人补件：回填字段值 / 补充文件 + 补件说明
  async supplementTask(code: string, payload: SupplementIn): Promise<TaskOut> {
    const { data } = await http.post<TaskOut>(
      `/api/tasks/${encodeURIComponent(code)}/supplement`, payload,
      { timeout: BUSINESS_PROCESSING_TIMEOUT_MS },
    )
    return data
  },

  async deleteTask(code: string): Promise<void> {
    await http.delete(`/api/tasks/${encodeURIComponent(code)}`)
  },

  async removeTaskDocument(code: string, documentId: number): Promise<TaskOut> {
    const { data } = await http.delete<TaskOut>(`/api/tasks/${encodeURIComponent(code)}/documents/${documentId}`)
    return data
  },

}
