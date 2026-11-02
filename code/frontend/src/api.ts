import axios from 'axios'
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
  Reviewer,
  RunSummary,
  TaskCreate,
  TaskDetail,
  RefreshParsingResponse,
  TaskOut,
  SupplementIn,
  BusinessReviewAdviceOut,
  BusinessReviewRun,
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

export const http = axios.create({ baseURL: appBase, timeout: 20000 })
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
      message.error(detail)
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

// 响应拦截：统一错误处理
http.interceptors.response.use(
  (resp) => resp,
  (error) => {
    if (error.code === 'ERR_CANCELED' || error.name === 'CanceledError') return Promise.reject(error)
    if (typeof error.config?.sessionToken === 'string'
      && error.config.sessionToken !== useAuthStore.getState().token) return Promise.reject(error)
    const status = error.response?.status
    const detail = apiErrorText(error.response?.data?.detail)
    if (status === 401) {
      if (error.config?.url?.split('?')[0] === '/api/auth/login') {
        message.error('用户名或密码错误，请使用本环境分配的账号和密码')
        return Promise.reject(error)
      }
      useAuthStore.getState().logout()
      navigate?.('/login')
      message.error('登录已过期，请重新登录')
    } else if (status === 403) {
      message.error(detail || '没有权限执行该操作')
    } else {
      message.error(detail || '请求失败，请稍后重试')
    }
    return Promise.reject(error)
  },
)

export const api = {
  async verifyDocumentFields(code: string, docId: number, items: { field_key: string; status: 'confirmed' | 'absent_in_source' | 'masked_in_source'; basis_note: string; source_ref: string }[]): Promise<TaskDetail> {
    const { data } = await http.post<TaskDetail>(`/api/tasks/${encodeURIComponent(code)}/documents/${docId}/field-verifications`, items, { timeout: BUSINESS_PROCESSING_TIMEOUT_MS })
    return data
  },
  async login(username: string, password: string): Promise<LoginResp> {
    const form = new URLSearchParams()
    form.append('username', username)
    form.append('password', password)
    const { data } = await http.post<LoginResp>('/api/auth/login', form)
    return data
  },

  async dashboard(): Promise<DashboardStats> {
    const { data } = await http.get<DashboardStats>('/api/tasks/dashboard')
    return data
  },

  async listTasks(mine = false, customerNo?: string): Promise<TaskOut[]> {
    const params: Record<string, unknown> = { mine }
    if (customerNo) params.customer_no = customerNo
    const { data } = await http.get<TaskOut[]>('/api/tasks', { params })
    return data
  },

  // 终审审核人列表（B 类最终结论指定收件人；默认取第一个）
  async listReviewers(): Promise<Reviewer[]> {
    const { data } = await http.get<Reviewer[]>('/api/tasks/reviewers')
    return data
  },

  // 经办人提交终审：把任务指派给选定复核者，状态流转到「待终审」
  async submitReview(code: string, reviewerId: number, comment = ''): Promise<TaskOut> {
    const { data } = await http.post<TaskOut>(
      `/api/tasks/${encodeURIComponent(code)}/submit-review`,
      { reviewer_id: reviewerId, comment },
    )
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
    updates: { field_key: string; value: unknown; source?: FieldSource | null; source_sha256?: string | null }[],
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
      timeout: 120000,
    })
    return data
  },

  async getParseRun(runId: string): Promise<ParseRunStatus> {
    const { data } = await http.get<ParseRunStatus>(`/api/parsing/runs/${encodeURIComponent(runId)}`)
    return data
  },

  async submitTaskFiles(files: File[], uploadId?: string): Promise<{ run_id: string; state: ParseRunStatus['state']; task_code?: string | null }> {
    const form = new FormData()
    files.forEach(file => form.append('files', file))
    form.append('create_task', 'true')
    if (uploadId) form.append('upload_id', uploadId)
    const { data } = await http.post<{ run_id: string; state: ParseRunStatus['state']; task_code?: string | null }>('/api/parsing/runs', form, { timeout: 120000 })
    return data
  },

  async listParseRuns(): Promise<ParseRunSummary[]> {
    const { data } = await http.get<ParseRunSummary[]>('/api/parsing/runs')
    return data
  },

  async continueParseTask(runId: string): Promise<{ run_id: string; task_code?: string | null; task_state?: string | null }> {
    const { data } = await http.post(`/api/parsing/runs/${encodeURIComponent(runId)}/task`, {}, { timeout: 20000 })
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
    const { data } = await http.get<MaterialSetsResponse>('/api/materials/sets', { timeout: 15000 })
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
      { responseType: 'blob', timeout: 60000 },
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

  // 审核人确认通过，归档
  async completeTask(code: string, comment = ''): Promise<TaskOut> {
    const { data } = await http.post<TaskOut>(
      `/api/tasks/${encodeURIComponent(code)}/complete`, { comment },
    )
    return data
  },

  async businessCases(signal?: AbortSignal): Promise<BusinessCase[]> {
    const { data } = await http.get<BusinessCase[]>('/api/tasks/cases', { signal, timeout: 15000 })
    return data
  },

  async businessReview(code: string): Promise<BusinessReviewRun> {
    const { data } = await http.get<BusinessReviewRun>(
      `/api/tasks/${encodeURIComponent(code)}/business-review`,
    )
    return data
  },

  async downloadBusinessReviewReport(code: string): Promise<Blob> {
    const { data } = await http.get<Blob>(
      `/api/tasks/${encodeURIComponent(code)}/business-review/report`,
      { responseType: 'blob' },
    )
    return data
  },

  async downloadBusinessReviewProcessReport(code: string): Promise<Blob> {
    const { data } = await http.get<Blob>(
      `/api/tasks/${encodeURIComponent(code)}/business-review/process-report`,
      { responseType: 'blob' },
    )
    return data
  },

  async runBusinessReview(code: string): Promise<BusinessReviewRun> {
    const { data } = await http.post<BusinessReviewRun>(
      `/api/tasks/${encodeURIComponent(code)}/business-review/run`, {}, { timeout: BUSINESS_PROCESSING_TIMEOUT_MS },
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
      { timeout: 90000 },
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

}
