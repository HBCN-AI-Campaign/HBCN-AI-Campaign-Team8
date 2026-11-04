import { useEffect, useRef, useState } from 'react'
import axios from 'axios'
import { useNavigate } from 'react-router-dom'
import {
  Alert,
  App,
  Button,
  Card,
  Collapse,
  ConfigProvider,
  Form,
  Input,
  InputNumber,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Tooltip,
  Typography,
  Upload,
  type TableColumnsType,
  type UploadFile,
} from 'antd'
import {
  ArrowLeftOutlined,
  CheckOutlined,
  InboxOutlined,
  SendOutlined,
  WarningFilled,
  EyeOutlined,
} from '@ant-design/icons'
import { api, apiErrorMessage } from '@/api'
import type { ParseResult, ParsedDocument, ParsedField, FieldSource, Customer } from '@/types'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import { useAuthStore } from '@/stores/auth'
import { isParseRunId, rememberParseRun } from '@/parsing/runStorage'
import { rowsText } from '@/parsing/fieldRowsText'
import { ValueText } from '@/parsing/ValueText'
import { createUploadId } from '@/parsing/uploadId'
import './CreateTaskView.css'

interface TaskForm {
  customer_no: string | null
  customer_name: string | null
  borrower: string
  drawdown_currency: string
  drawdown_amount: string | null
}

const emptyCaseInput = {
  customer_no: '', customer_name_zh: '', customer_name_en: '', association_confirmation_required: false,
}

function fieldNeedsReview(field: ParsedField): boolean {
  return (field.issues?.length ?? 0) > 0
    || !['accepted', 'confirmed', 'verified'].includes(field.verification_status ?? field.status ?? '')
}

function pendingFieldCount(doc: ParsedDocument): number {
  return doc.fields.filter(fieldNeedsReview).length
}

function hasValue(value: ParsedField['value']): boolean {
  if (value == null) return false
  if (typeof value === 'string') return value.trim().length > 0
  if (Array.isArray(value)) return value.length > 0
  return true
}

function hasValidSource(source: ParsedField['source']): source is NonNullable<ParsedField['source']> {
  const bbox = source?.bbox
  return Number.isInteger(source?.page) && (source?.page ?? 0) > 0
    && Array.isArray(bbox) && bbox.length === 4 && bbox.every(Number.isFinite)
    && bbox[2] > bbox[0] && bbox[3] > bbox[1]
}

function parseAmount(value: ParseResult['suggested_amount']): string | null {
  if (value == null || String(value).trim() === '') return null
  const literal = String(value).trim()
  return /^\d+(?:\.\d+)?$/.test(literal) ? literal : null
}

function summarizeParse(result: ParseResult) {
  const fields = result.documents.flatMap((doc) => doc.fields)
  const unresolved = fields.filter(fieldNeedsReview)
  const candidateFields = fields.filter((field) => Boolean(field.raw_value?.trim()) || (field.candidates?.length ?? 0) > 0)
  const imageReviewBlocked = result.documents.some((doc) => (doc.issues ?? []).some((issue) =>
    typeof issue === 'object' && issue !== null && 'code' in issue
      && (issue as { code?: unknown }).code === 'IMAGE_REQUEST_DISABLED',
  ))
  return {
    total: fields.length,
    emptyDocuments: result.documents.filter((doc) => doc.fields.length === 0).length,
    blank: fields.filter((field) => !hasValue(field.value)).length,
    missing: fields.filter((field) => field.status === 'missing').length,
    unresolved: unresolved.length,
    noLocator: fields.filter((field) => !hasValidSource(field.source)).length,
    candidateFields: candidateFields.length,
    imageReviewBlocked,
  }
}

function ensureParsedDocuments(result: ParseResult) {
  if (!result.documents.length) {
    throw new Error('未返回解析单据，尚未创建审核任务。请核对处理提示后重试；如已提交，请先到我的待办核对状态，避免重复上传。')
  }
}

function taskCreationError(error: unknown): string {
  return axios.isAxiosError(error) && ['ECONNABORTED', 'ETIMEDOUT'].includes(error.code ?? '')
    ? '创建任务等待超时，处理可能仍在继续。请先到我的待办查看是否已生成任务，勿重复上传或创建；现有解析编号已保留。'
    : parseErrorMessage(error)
}

const FIELD_ISSUE_LABELS: Record<string, string> = {
  CONFLICTING_VALUES: '候选值冲突',
  EVIDENCE_MISSING_OR_UNKNOWN: '缺少可核实的原文证据',
  EVIDENCE_SPANS_MULTIPLE_PAGES: '证据跨页，需人工核对',
  IDENTIFIER_SOURCE_INCOMPLETE: '编号原文不完整',
  INVALID_EVIDENCE_COORDINATES: '原文坐标无效',
  INVALID_FIELD_TYPE: '字段格式无法确认',
  LOW_OCR_SCORE: 'OCR 置信度低',
  NO_VALUE: '没有可确认的候选值',
  NOT_FOUND: '未识别到该字段',
  RAW_VALUE_NOT_GROUNDED: '候选原文无法在 OCR 文本中核实',
  VALUE_SOURCE_MISMATCH: '识别值与原文不一致',
  VISUAL_REVIEW_REQUIRED: '需查看原件图像核对',
  VISUAL_AMBIGUOUS: '原件标记不清',
  // 以下为"已落表但留有痕迹"的提示，不代表没有取到值
  EVIDENCE_REBOUND: '模型给的位置有误，已按原文重新定位',
  GROUNDED_LOOSE: '原文为模糊匹配，建议核对',
  GROUNDED_SEGMENTS: '原文为分段匹配，建议核对',
  VALUE_RECOVERED_FROM_RAW: '数值由原文引文解析得到',
  AI_UNRESOLVED_PREFILL: 'AI 未能确认，已按候选预填（待核实）',
  LABEL_TEXT_NOT_VALUE: '识别到的是表格提示语，已拒绝作为取值',
}

function issueLabel(code: string): string {
  return FIELD_ISSUE_LABELS[code] ?? '需要人工核对'
}

function candidateDisplay(candidate: NonNullable<ParsedField['candidates']>[number]): string {
  const value = candidate.raw_value ?? candidate.value ?? candidate.normalized_value
  if (typeof value === 'string' || typeof value === 'number') return String(value)
  if (value == null) return '无候选值'
  try {
    return JSON.stringify(value)
  } catch {
    return '复杂候选值'
  }
}

function parseErrorMessage(error: unknown): string {
  return apiErrorMessage(error, '解析未完成，请查看处理状态和材料提示。')
}

function fieldStatusLabel(status?: string): string {
  if (status === 'accepted') return '已识别'
  if (status === 'confirmed') return '人工确认'
  if (status === 'verified') return '已核实'
  if (status === 'unreadable') return '不可读'
  if (status === 'conflict') return '候选冲突'
  if (status === 'missing') return '未识别'
  return '待核实'
}

function fieldStatusColor(status?: string): string {
  if (status === 'accepted' || status === 'confirmed' || status === 'verified') return 'success'
  if (status === 'conflict') return 'error'
  return 'warning'
}

function fieldWasChanged(field: ParsedField): boolean {
  return Object.prototype.hasOwnProperty.call(field, 'machine_value')
    && JSON.stringify(field.value) !== JSON.stringify(field.machine_value)
}

function withMachineValues(result: ParseResult): ParseResult {
  return {
    ...result,
    documents: result.documents.map((doc) => ({
      ...doc,
      fields: doc.fields.map((field) => ({ ...field, machine_value: field.value })),
    })),
  }
}

function toDocumentInputs(result: ParseResult) {
  return result.documents.map((doc) => ({
    parse_run_id: result.parse_run_id,
    doc_code: doc.doc_code,
    type_code: doc.type_code,
    fields: Object.fromEntries(doc.fields.map((field) => [field.key, field.value])),
    pdf_file: doc.pdf_file ?? null,
    field_sources: Object.fromEntries(doc.fields.filter((field) => hasValidSource(field.source)).map((field) => [
      field.key,
      { ...(field.source ?? {}), confidence: field.confidence },
    ])),
    field_confirmations: Object.fromEntries(doc.fields.filter((field) =>
      fieldWasChanged(field),
    ).map((field) => [field.key, field.confirmation_reason?.trim() ?? ''])),
  }))
}

export default function CreateTaskView() {
  const navigate = useNavigate()
  const { message } = App.useApp()
  const token = useAuthStore(state => state.token)
  const mounted = useRef(false)
  const waiting = useRef(new AbortController())
  // React's loading state updates after the handler; block a second request immediately.
  const activeRequest = useRef<AbortSignal | null>(null)
  const sessionIsCurrent = (startedToken: string) => mounted.current && useAuthStore.getState().token === startedToken

  const [step, setStep] = useState<0 | 1>(0)
  const [fileList, setFileList] = useState<UploadFile[]>([])
  const files = fileList.flatMap(file => file.originFileObj ? [file.originFileObj] : [])
  const [parsing, setParsing] = useState(false)
  const [parseProgress, setParseProgress] = useState('')
  const [parseError, setParseError] = useState('')
  const [creating, setCreating] = useState(false)
  const [parsed, setParsed] = useState<ParseResult | null>(null)
  const [caseInput, setCaseInput] = useState(emptyCaseInput)
  const caseReady = Boolean(caseInput.customer_no.trim() && caseInput.customer_name_zh.trim() && caseInput.customer_name_en.trim())
  const currentCaseInput = () => ({ ...caseInput, customer_no: caseInput.customer_no.trim(),
    customer_name_zh: caseInput.customer_name_zh.trim(), customer_name_en: caseInput.customer_name_en.trim() })

  const [activeDocs, setActiveDocs] = useState<string[]>([])
  const [taskForm, setTaskForm] = useState<TaskForm>({
    customer_no: null,
    customer_name: null,
    borrower: '',
    drawdown_currency: '',
    drawdown_amount: null,
  })

  // 客户搜索下拉（识别后自动选中建议客户，可搜索改选）
  const [custOptions, setCustOptions] = useState<Customer[]>([])
  const [custSearching, setCustSearching] = useState(false)
  const customerSearch = useRef(0)

  // 定位原文（PDF 预览 + 高亮）
  const [pdfVisible, setPdfVisible] = useState(false)
  const [pdfSource, setPdfSource] = useState<FieldSource | null>(null)

  const goBack = () => navigate('/dashboard')

  useEffect(() => {
    mounted.current = true
    waiting.current = new AbortController()
    return () => { mounted.current = false; waiting.current.abort() }
  }, [token])

  useEffect(() => {
    setParsed(null)
    setStep(0)
    setFileList([])
    setParsing(false)
    setCreating(false)
    setParseError('')
    setCaseInput(emptyCaseInput)
    customerSearch.current += 1
    setCustOptions([])
    setCustSearching(false)
  }, [token])

  const keepParseRun = (runId: string) => {
    if (!sessionIsCurrent(token)) return
    rememberParseRun(token, runId)
  }

  // 上传列表变化（阻止自动上传，手动收集 File）
  const onUploadChange = (info: { fileList: UploadFile[] }) => {
    if (parsing || creating || activeRequest.current === waiting.current.signal) return
    setFileList(info.fileList)
  }

  const openFieldReview = (result: ParseResult) => {
    customerSearch.current += 1
    setCustSearching(false)
    const res = withMachineValues(result)
    setParsed(res)
    setTaskForm({
      customer_no: res.suggested_customer_no ?? null,
      customer_name: res.suggested_customer_name ?? null,
      borrower: res.suggested_borrower ?? '',
      drawdown_currency: res.suggested_currency ?? '',
      drawdown_amount: parseAmount(res.suggested_amount),
    })
    if (res.suggested_customer_no && res.suggested_customer_name) {
      setCustOptions([
        { id: -1, customer_no: res.suggested_customer_no, name: res.suggested_customer_name },
      ])
    } else {
      setCustOptions([])
    }
    setActiveDocs(res.documents.map((_, i) => String(i)))
    setStep(1)
  }

  // 从待办的处理记录打开时自动读取结果，无需用户填写技术编号。
  useEffect(() => {
    const runId = new URLSearchParams(window.location.search).get('run') ?? ''
    if (!isParseRunId(runId)) return
    let cancelled = false
    const signal = waiting.current.signal
    activeRequest.current = signal
    setParsing(true)
    setParseProgress('正在读取材料处理状态')
    void (async () => {
      try {
        const result = await api.resumeParseRun(runId, progress => {
          if (!cancelled && sessionIsCurrent(token)) setParseProgress(progress)
        }, signal)
        if (cancelled || !sessionIsCurrent(token)) return
        if (result.task_code) {
          navigate(`/tasks/${encodeURIComponent(result.task_code)}`)
        } else if (result.create_task) {
          navigate('/dashboard')
        } else {
          const restored = { ...result, parse_run_id: result.parse_run_id ?? runId }
          ensureParsedDocuments(restored)
          openFieldReview(restored)
        }
      } catch (error) {
        if (!cancelled && sessionIsCurrent(token) && (error as { code?: string }).code !== 'ERR_CANCELED') {
          setParseError(parseErrorMessage(error))
        }
      } finally {
        if (activeRequest.current === signal) activeRequest.current = null
        if (!cancelled && sessionIsCurrent(token)) setParsing(false)
      }
    })()
    return () => { cancelled = true }
    // Read the selected record once per account, not when form values change.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token])

  // Only the latest search may replace the visible customer options.
  const searchCustomers = async (keyword: string) => {
    if (!sessionIsCurrent(token)) return
    const request = ++customerSearch.current
    const signal = waiting.current.signal
    const isCurrent = () => !signal.aborted && sessionIsCurrent(token) && customerSearch.current === request
    setCustSearching(true)
    try {
      const rows = await api.searchCustomers(keyword, 20)
      if (isCurrent()) setCustOptions(rows)
    } catch {
      // The API interceptor reports search failures once.
    } finally {
      if (isCurrent()) setCustSearching(false)
    }
  }

  // 选中某客户
  const onSelectCustomer = (customerNo: string | undefined) => {
    const hit = custOptions.find((c) => c.customer_no === customerNo)
    setTaskForm((s) => ({
      ...s,
      customer_no: customerNo ?? null,
      customer_name: hit?.name ?? null,
    }))
  }

  // 字段编辑：不可变更新 parsed
  const updateField = (docIdx: number, fieldIdx: number, value: ParsedField['value']) => {
    setParsed((prev) => {
      if (!prev) return prev
      const documents = prev.documents.map((d, di) => {
        if (di !== docIdx) return d
        const fields = d.fields.map((f, fi) => (fi === fieldIdx ? { ...f, value } : f))
        return { ...d, fields }
      })
      return { ...prev, documents }
    })
  }

  const updateConfirmation = (docIdx: number, fieldIdx: number, reason: string) => {
    setParsed((prev) => prev ? {
      ...prev,
      documents: prev.documents.map((doc, di) => di !== docIdx ? doc : {
        ...doc,
        fields: doc.fields.map((field, fi) => fi === fieldIdx
          ? { ...field, confirmation_reason: reason }
          : field),
      }),
    } : prev)
  }

  const locateParsed = (doc: ParsedDocument, row: ParsedField) => {
    const source = row.source
    if (!doc.pdf_file || !hasValidSource(source)) {
      message.info('该字段没有有效页码和坐标，无法定位原文')
      return
    }
    setPdfSource({
      doc_code: doc.doc_code,
      type_code: doc.type_code,
      pdf_file: doc.pdf_file,
      page: source.page,
      bbox: source.bbox,
    })
    setPdfVisible(true)
  }

  const uploadSubmission = useRef<{ files: File[]; id: string } | null>(null)
  // Reuse the same acceptance identity if a response is lost, without a second task.
  const uploadAndCreate = async () => {
    if (!sessionIsCurrent(token) || !files.length || creating || parsing
      || activeRequest.current === waiting.current.signal) return
    if (!caseReady) { message.info('请先填写本次客户号及中英文名称'); return }
    const signal = waiting.current.signal
    activeRequest.current = signal
    setParseError('')
    setParseProgress('正在上传材料，接收后将由后台继续解析和初审')
    setCreating(true)
    setParsing(true)
    try {
      if (!uploadSubmission.current || files.length !== uploadSubmission.current.files.length
        || files.some((file, index) => file !== uploadSubmission.current!.files[index])) {
        uploadSubmission.current = { files: [...files], id: createUploadId() }
      }
      const accepted = await api.submitTaskFiles(files, uploadSubmission.current.id, currentCaseInput())
      if (signal.aborted || !sessionIsCurrent(token)) return
      if (!isParseRunId(accepted.run_id)) throw new Error('未取得服务端处理编号，请先刷新我的待办核对提交结果')
      keepParseRun(accepted.run_id)
      message.success(accepted.task_code ? `任务 ${accepted.task_code} 已保存，后台继续解析和初审`
        : '材料已接收，后台将继续解析和初审；退出后可在我的待办查看进度')
      navigate(accepted.task_code ? `/tasks/${encodeURIComponent(accepted.task_code)}` : '/dashboard')
    } catch (error) {
      if (signal.aborted || !sessionIsCurrent(token)) return
      const detail = `${parseErrorMessage(error)} 请先查看我的待办，核对是否已接收，避免重复上传。`
      setParseError(detail)
    } finally {
      if (activeRequest.current === signal) activeRequest.current = null
      if (!signal.aborted && sessionIsCurrent(token)) { setParsing(false); setCreating(false) }
    }
  }

  // 可选的分步解析流程：确认保存当前工作值。
  const confirmCreate = async () => {
    if (!sessionIsCurrent(token) || !parsed || creating || parsing
      || activeRequest.current === waiting.current.signal) return
    if (!caseReady) { message.info('请先填写本次客户号及中英文名称'); return }
    if (!parsed.parse_run_id) {
      message.error('解析结果缺少服务端凭据，请重新上传并解析')
      setStep(0)
      return
    }
    const signal = waiting.current.signal
    activeRequest.current = signal
    setCreating(true)
    try {
      const documents = toDocumentInputs(parsed)
      const created = await api.createTask({
        submission_run_id: parsed.parse_run_id,
        ...currentCaseInput(),
        borrower: taskForm.borrower,
        drawdown_currency: taskForm.drawdown_currency,
        drawdown_amount: taskForm.drawdown_amount,
        documents,
      })
      if (signal.aborted || !sessionIsCurrent(token)) return
      message.success(`任务 ${created.task_code} 已保存${created.customer_no ? '' : '，客户待关联'}`)
      navigate(`/tasks/${encodeURIComponent(created.task_code)}`)
    } catch (error) {
      if (signal.aborted || !sessionIsCurrent(token)) return
      const detail = taskCreationError(error)
      setParseError(detail)
    } finally {
      if (activeRequest.current === signal) activeRequest.current = null
      if (!signal.aborted && sessionIsCurrent(token)) setCreating(false)
    }
  }

  // 单份单据的字段编辑表格列
  const fieldColumns = (doc: ParsedDocument, docIdx: number): TableColumnsType<ParsedField> => [
    {
      title: '字段',
      width: 160,
      render: (_, row) => (
        <span>
          {row.label}{' '}
          {fieldNeedsReview(row) && (
            <Tooltip title="字段有待核实状态或解析问题，请查看状态与依据">
              <WarningFilled style={{ color: 'var(--amber)' }} />
            </Tooltip>
          )}
        </span>
      ),
    },
    {
      title: '识别值（可编辑）',
      render: (_, row, fieldIdx) => {
        const reviewStyle = fieldNeedsReview(row)
          ? { background: '#fff8e6', boxShadow: '0 0 0 1px var(--amber) inset' }
          : undefined
        if (row.kind === 'json') {
          // 行字段给人看的是"哪一家、哪个品种、多少钱"，不是内部行结构。
          // 行字段这里只读（要改在核对面板按行改），按统一口径限高滚动，不折叠、不截断。
          return (
            <div
              style={{
                border: '1px solid #d9d9d9', borderRadius: 6, padding: '4px 8px',
                fontSize: 13, lineHeight: 1.7, background: '#fafafa',
              }}
            >
              <ValueText text={rowsText(row.key, row.value) || '未识别'} />
            </div>
          )
        }
        if (row.kind === 'list') {
          return (
            <Select
              aria-label={row.label}
              mode="tags"
              value={(row.value as string[]) || []}
              style={{ width: '100%', ...reviewStyle }}
              onChange={(v) => updateField(docIdx, fieldIdx, v)}
            />
          )
        }
        if (row.kind === 'currency' || row.kind === 'number') {
          return (
            <InputNumber<string>
              aria-label={row.label}
              stringMode
              controls={false}
              value={row.value == null ? null : String(row.value)}
              style={{ width: '100%', ...reviewStyle }}
              onChange={(v) => updateField(docIdx, fieldIdx, v)}
            />
          )
        }
        return (
          // 文本字段也按统一口径：短值就是一行输入框，长值（用途、提款方式这类）自己撑到
          // 约 240px 就在框内滚，不压成一行让人横向拖着看。
          <Input.TextArea
            aria-label={row.label}
            value={(row.value as string | null | undefined) ?? ''}
            autoSize={{ minRows: 1, maxRows: 10 }}
            style={{ fontSize: 13, lineHeight: 1.7, ...reviewStyle }}
            onChange={(e) => updateField(docIdx, fieldIdx, e.target.value)}
          />
        )
      },
    },
    {
      title: '状态 / 问题',
      width: 190,
      render: (_, row) => {
        const issues = row.issues ?? []
        return (
          <Space direction="vertical" size={2}>
            <Tag color={fieldWasChanged(row) ? 'warning' : fieldStatusColor(row.verification_status ?? row.status)}>{fieldWasChanged(row) ? '已更正（说明可空，保存留痕）' : fieldStatusLabel(row.verification_status ?? row.status)}</Tag>
            {row.value_origin && <Tag>{({ code: '代码', ai: 'AI', human: '人工', unknown: '来源未知' })[row.value_origin]}</Tag>}
            {row.reason && <span>{row.reason}</span>}
            {row.reminder && <Typography.Text type="warning">提醒：{Array.isArray(row.reminder) ? row.reminder.join('；') : row.reminder}</Typography.Text>}
            {issues.length > 0 && (
              <Tooltip title={issues.map((code) => `${issueLabel(code)} (${code})`).join('；')}>
                <span style={{ color: 'var(--muted)', fontSize: 12 }}>
                  {issueLabel(issues[0])}{issues.length > 1 ? ` +${issues.length - 1}` : ''}
                </span>
              </Tooltip>
            )}
          </Space>
        )
      },
    },
    {
      title: '候选原文',
      width: 240,
      render: (_, row) => {
        const candidates = row.candidates ?? []
        const active = candidates.filter((candidate) => !candidate.superseded)
        const values = active.slice(0, 3).map((candidate, index) => (
          <div key={`${candidate.method ?? 'candidate'}-${index}`} style={{ marginBottom: 3 }}>
            <span>{candidateDisplay(candidate)}</span>
            {candidate.method && <Tag style={{ marginLeft: 4 }}>{candidate.method}</Tag>}
            {(candidate.issues?.length ?? 0) > 0 && (
              <Tooltip title={candidate.issues?.map(issueLabel).join('；')}>
                <WarningFilled style={{ color: 'var(--amber)', marginLeft: 4 }} />
              </Tooltip>
            )}
          </div>
        ))
        return candidates.length > 0 || row.raw_value ? (
          <div style={{ fontSize: 12, wordBreak: 'break-word' }}>
            {row.raw_value && <div>选中原文：{row.raw_value}</div>}
            {values}
            {active.length > 3 && <span style={{ color: 'var(--muted)' }}>另有 {active.length - 3} 个候选</span>}
          </div>
        ) : <span style={{ color: 'var(--muted)' }}>无候选证据</span>
      },
    },
    {
      title: '更正说明',
      width: 230,
      render: (_, row, fieldIdx) => fieldWasChanged(row) ? (
        <Input.TextArea
          aria-label={`${row.label}核实说明`}
          rows={2}
          value={row.confirmation_reason}
          placeholder="核实说明可空，保存会记录修改"
          onChange={(event) => updateConfirmation(docIdx, fieldIdx, event.target.value)}
        />
      ) : <span style={{ color: 'var(--muted)' }}>—</span>,
    },
    {
      title: '置信度',
      width: 110,
      render: (_, row) => (
        <Tag>
          {typeof row.confidence === 'number' && Number.isFinite(row.confidence) && row.confidence >= 0 && row.confidence <= 1
            ? `${(row.confidence * 100).toFixed(0)}%` : '未知'}
        </Tag>
      ),
    },
    {
      title: '原文定位',
      width: 180,
      align: 'center',
      render: (_, row) => hasValidSource(row.source) && doc.pdf_file ? (
        <Space direction="vertical" size={0}>
          <span style={{ fontSize: 11, color: 'var(--muted)' }}>
            第 {row.source!.page} 页 · [{row.source!.bbox!.map((value) => Number(value.toFixed(4))).join(', ')}]
          </span>
          <Button type="link" size="small" onClick={() => locateParsed(doc, row)}>
            <EyeOutlined style={{ marginRight: 2 }} />
            查看原文
          </Button>
        </Space>
      ) : <Tag color="warning">无法定位</Tag>,
    },
  ]

  return (
    <div>
      <div
        className="page-head"
        style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}
      >
        <div>
          <h2>发起审核任务</h2>
          <p>填写本次客户信息 → 上传材料 → 自动识别与审核 → 进入审核工作台</p>
        </div>
        <Button icon={<ArrowLeftOutlined />} onClick={goBack}>
          返回工作台
        </Button>
      </div>

      {parseError && (
        <Alert
          type="error"
          showIcon
          closable
          onClose={() => setParseError('')}
          style={{ marginBottom: 16 }}
          message="材料处理状态待确认"
          description={parseError}
          action={<Button size="small" onClick={goBack}>查看我的待办</Button>}
        />
      )}

      {parsing && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message={parseProgress || '正在提交或读取材料处理状态'}
        />
      )}

      {creating && !parsing && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="正在提交任务，请稍候；可在我的待办查看处理进度"
        />
      )}

      <Card title="本次客户信息" className="create-task-customer" style={{ marginBottom: 16 }}>
        <Form layout="vertical" className="create-task-customer-fields">
          <Form.Item label="客户号" required>
            <Input aria-label="本次客户号" maxLength={32} value={caseInput.customer_no} disabled={parsing || creating}
              onChange={event => setCaseInput(previous => ({ ...previous, customer_no: event.target.value }))} />
          </Form.Item>
          <Form.Item label="客户中文名称" required>
            <Input aria-label="本次客户中文名称" maxLength={256} value={caseInput.customer_name_zh} disabled={parsing || creating}
              onChange={event => setCaseInput(previous => ({ ...previous, customer_name_zh: event.target.value }))} />
          </Form.Item>
          <Form.Item label="客户英文名称" required>
            <Input aria-label="本次客户英文名称" maxLength={256} value={caseInput.customer_name_en} disabled={parsing || creating}
              onChange={event => setCaseInput(previous => ({ ...previous, customer_name_en: event.target.value }))} />
          </Form.Item>
        </Form>
        <Space wrap>
          <Switch aria-label="审核前确认材料关联" checked={caseInput.association_confirmation_required} disabled={parsing || creating}
            onChange={checked => setCaseInput(previous => ({ ...previous, association_confirmation_required: checked }))} />
          <span>审核前确认材料关联</span>
          <Typography.Text type="secondary">开启后，识别关联完成时等待经办人确认，再开始审核。</Typography.Text>
        </Space>
        <p className="muted">本次输入随任务保存，并与授信函借款人独立核对；识别结果不会覆盖这里的名称。</p>
      </Card>

      {/* 步骤 1：上传 */}
      {step === 0 && (
        <Card
          className="create-task-upload"
          title="📎 上传材料"
        >
          <Upload.Dragger
            multiple
            disabled={!caseReady || parsing || creating}
            fileList={fileList}
            accept=".pdf,.png,.jpg,.jpeg,.webp"
            beforeUpload={() => false}
            onChange={onUploadChange}
          >
            <p className="ant-upload-drag-icon">
              <InboxOutlined />
            </p>
            <p className="ant-upload-text">点击或拖拽上传材料</p>
            <p className="ant-upload-hint">支持 PDF 或图片，可多选；原始文件名会保留用于材料类型推断</p>
          </Upload.Dragger>

          <Alert
            type="info"
            showIcon
            style={{ marginTop: 14 }}
            message="默认自动解析并进入审核工作台。缺失、低置信度或无法定位的内容会保留为待核实，不会被假设为通过。"
          />

          <div className="create-task-upload-actions">
              <Button
                type="primary"
                icon={<SendOutlined />}
                loading={creating || parsing}
                disabled={!caseReady || !files.length}
                onClick={uploadAndCreate}
              >
                {caseInput.association_confirmation_required ? '上传并识别材料关联' : '上传并自动初审'}（{files.length}份）
              </Button>
          </div>
        </Card>
      )}

      {/* 步骤 2：复核编辑 */}
      {step === 1 && parsed && (
        <ConfigProvider componentDisabled={creating}>
          {parsed.parse_run_id && (
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 14 }}
              message={`解析编号：${parsed.parse_run_id}`}
            />
          )}
          {(() => {
            const quality = summarizeParse(parsed)
            return (
              <Alert
                type={quality.unresolved || quality.noLocator || quality.emptyDocuments || quality.imageReviewBlocked ? 'warning' : 'success'}
                showIcon
                style={{ marginBottom: 14 }}
                message={`解析完成：${quality.total} 个字段中 ${quality.unresolved} 项待核实，${quality.missing} 项未识别，${quality.noLocator} 项无法定位。`}
                description={[
                  `${quality.blank} 个字段值为空，${quality.candidateFields} 项仍有候选原文供核对。空值会原样保存并触发相应待复核规则，不会判成通过。`,
                  quality.emptyDocuments ? `${quality.emptyDocuments} 份单据没有可展示的结构化字段。` : '',
                  quality.imageReviewBlocked ? '部分需要看图确认的字段未完成图像复核；请人工查看原件，或重新解析。' : '',
                ].filter(Boolean).join(' ')}
              />
            )
          })()}
          <Card title="任务基本信息（可修改）" style={{ marginBottom: 16 }}>
            <Form layout="inline">
              <Form.Item label="任务编号">
                <Tooltip title="任务编号由系统在创建时自动生成（格式 年份-序号）">
                  <Tag color="default" style={{ height: 32, lineHeight: '30px', fontSize: 14 }}>
                    创建时自动生成
                  </Tag>
                </Tooltip>
              </Form.Item>
              {!caseReady && <>
              <Form.Item
                label="客户"
                required
                validateStatus={taskForm.customer_no ? 'success' : 'warning'}
                help={taskForm.customer_no ? undefined : '客户尚未关联，保存时将保留待关联状态'}
              >
                <Select
                  showSearch
                  allowClear
                  placeholder="按客户号 / 名称搜索"
                  style={{ width: 300 }}
                  value={taskForm.customer_no ?? undefined}
                  filterOption={false}
                  loading={custSearching}
                  onSearch={searchCustomers}
                  onFocus={() => {
                    if (custOptions.length === 0) searchCustomers('')
                  }}
                  onChange={onSelectCustomer}
                  notFoundContent={custSearching ? '搜索中…' : '无匹配客户'}
                  options={custOptions.map((c) => ({
                    value: c.customer_no,
                    label: `${c.customer_no} · ${c.name}`,
                  }))}
                />
              </Form.Item>
              <Form.Item label="借款人">
                <Input
                  style={{ width: 240 }}
                  value={taskForm.borrower}
                  onChange={(e) => setTaskForm((s) => ({ ...s, borrower: e.target.value }))}
                />
              </Form.Item>
              </>}
              <Form.Item label="提款币种">
                <Input
                  style={{ width: 110 }}
                  value={taskForm.drawdown_currency}
                  onChange={(e) =>
                    setTaskForm((s) => ({ ...s, drawdown_currency: e.target.value }))
                  }
                />
              </Form.Item>
              <Form.Item label="提款金额">
                <InputNumber<string>
                  aria-label="任务提款金额"
                  stringMode
                  min="0"
                  step={100000}
                  controls={false}
                  style={{ width: 180 }}
                  value={taskForm.drawdown_amount}
                  onChange={(v) => setTaskForm((s) => ({ ...s, drawdown_amount: v }))}
                />
              </Form.Item>
            </Form>
          </Card>

          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 14 }}
            message="黄色高亮字段为识别置信度较低项，请经办人重点复核；所有字段均可直接修改。"
          />

          <Collapse
            activeKey={activeDocs}
            onChange={(keys) => setActiveDocs(keys as string[])}
            items={parsed.documents.map((doc, di) => ({
              key: String(di),
              label: (
                <span>
                  <Tag style={{ marginRight: 8 }}>{doc.doc_code}</Tag>
                  <strong>{doc.type_label}</strong>
                  <span style={{ color: 'var(--muted)', fontSize: 12, marginLeft: 8 }}>
                    · {doc.source_filename}
                  </span>
                  {pendingFieldCount(doc) > 0 && (
                    <Tag color="warning" style={{ marginLeft: 10 }}>
                      {pendingFieldCount(doc)} 项待复核
                    </Tag>
                  )}
                  {(doc.issues?.length ?? 0) > 0 && (
                    <Tooltip title={(doc.issues ?? []).map((issue) =>
                      typeof issue === 'object' && issue !== null && 'code' in issue
                        ? String((issue as { code: unknown }).code)
                        : '单据解析存在问题',
                    ).join('；')}>
                      <Tag color="warning" style={{ marginLeft: 4 }}>{doc.issues?.length} 个解析问题</Tag>
                    </Tooltip>
                  )}
                </span>
              ),
              children: (
                <Table<ParsedField>
                  rowKey="key"
                  size="small"
                  bordered
                  dataSource={doc.fields}
                  columns={fieldColumns(doc, di)}
                  pagination={false}
                />
              ),
            }))}
          />

          <div style={{ marginTop: 18, textAlign: 'right' }}>
            <Space>
              <Button onClick={() => setStep(0)}>返回材料列表</Button>
              <Button type="primary" icon={<CheckOutlined />} loading={creating} onClick={confirmCreate}>
                保存任务
              </Button>
            </Space>
          </div>
        </ConfigProvider>
      )}

      {/* 定位原文：PDF 预览 + 高亮 */}
      <PdfSourceViewer
        visible={pdfVisible}
        source={pdfSource}
        onClose={() => setPdfVisible(false)}
      />
    </div>
  )
}
