import { useEffect, useMemo, useRef, useState } from 'react'
import axios from 'axios'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import {
  App as AntdApp,
  Alert,
  Badge,
  Button,
  Card,
  Checkbox,
  Col,
  Collapse,
  Drawer,
  Dropdown,
  Empty,
  Form,
  Input,
  Modal,
  Result,
  Row,
  Space,
  Spin,
  Splitter,
  Select,
  Table,
  Tabs,
  Tag,
  Tooltip,
} from 'antd'
import {
  ArrowLeftOutlined,
  CheckOutlined,
  DownloadOutlined,
  EditOutlined,
  EyeOutlined,
  FileDoneOutlined,
  MailOutlined,
  PaperClipOutlined,
  ReloadOutlined,
  RollbackOutlined,
  SendOutlined,
  RobotOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { useAuthStore } from '@/stores/auth'
import { api, apiErrorMessage } from '@/api'
import { checkText, checkType, DIMENSION_NAME, statusText, statusType, typeLabel } from '@/utils'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import type { BusinessReviewFinding, CheckResult, DocumentOut, ExecutionInfo, FieldSource } from '@/types'
import { useChecks, toRows, type RowData } from './task-object/hooks/useChecks'
import { useBusinessReview } from './task-object/hooks/useBusinessReview'
import { usePdfLocator } from './task-object/hooks/usePdfLocator'
import { useSupplement } from './task-object/hooks/useSupplement'
import { useObjectGraph } from './task-object/hooks/useObjectGraph'
import MaterialSidebar from './task-object/MaterialSidebar'
import TaskBusinessOverview from './task-object/TaskBusinessOverview'
import WorkbenchAssistant from './task-object/WorkbenchAssistant'
import './task-object/TaskReviewWorkspace.css'
import SupplementDocuments from '@/business-review/SupplementDocuments'
import BusinessReviewPanel from './task-object/BusinessReviewPanel'
import ParsingEvidencePanel, { type FieldRow } from './task-object/ParsingEvidencePanel'
import { summarizeFieldResolution, type FieldResolutionSummary } from './task-object/fieldResolution'
import FieldResolutionNotice from './task-object/FieldResolutionNotice'
import { findingNeedsAction, reviewVersionKey, summarizeReview } from './task-object/reviewSnapshot'
import { aiExecutionError, countRisks, findingRisk, findingsForRisk, findingsForScopeWithChecks, highestRisk, riskLabels, type RiskFilter } from './task-object/reviewRisk'
import { validReviewLocation } from './task-object/reviewEvidence'
import GlossaryText from './task-object/glossary/GlossaryText'
import { useGlossary } from './task-object/glossary/useGlossary'

async function processReportErrorMessage(error: unknown): Promise<string> {
  if (axios.isAxiosError(error) && error.response?.status === 409) {
    let data = error.response.data
    if (data instanceof Blob) {
      try { data = JSON.parse(await data.text()) } catch { /* Keep the state-specific fallback. */ }
    }
    const detail = typeof data?.detail === 'string' ? data.detail.trim() : ''
    if (detail === '尚无审核记录可导出过程报告') return '审核过程报告尚未生成，请等待首轮审核结果。'
    return detail || '当前任务状态暂不支持查看或下载审核过程报告。'
  }
  return apiErrorMessage(error, '审核过程报告暂时无法查看或下载。')
}

export default function TaskObjectView({ taskCode }: { taskCode?: string } = {}) {
  const { code: routeCode = '' } = useParams<{ code: string }>()
  const code = taskCode ?? routeCode
  const pageGeneration = useRef(0)
  const pageCode = useRef(code); pageCode.current = code
  const isCurrentPage = (generation: number) => generation === pageGeneration.current && pageCode.current === code
  useEffect(() => () => { pageGeneration.current += 1 }, [code])
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const requestedTab = searchParams.get('tab')
  const { message } = AntdApp.useApp()
  const role = useAuthStore((s) => s.role)
  const displayName = useAuthStore((s) => s.displayName)
  const { review, loading: reviewLoading, error: reviewReadError, load: loadReview, applyReview } = useBusinessReview(code, false)
  const reviewLoaded = !reviewLoading && review !== null
  const reviewVerified = reviewLoaded && review.is_current
  const processReportAvailable = Boolean(review?.run_id) && !reviewReadError
  const reviewFindings = review?.findings ?? []
  const reviewPending = reviewFindings.filter(findingNeedsAction).length
  const reviewVersion = useMemo(() => review ? reviewVersionKey(review) : '', [review])
  const ruleSnapshot = review?.decision_model?.rule_settings_snapshot
  const ruleSnapshotHash = ruleSnapshot?.status === 'recorded' ? ruleSnapshot.snapshot_hash : null
  const [refreshingParsing, setRefreshingParsing] = useState(false)
  const [resolvingFieldsWithAi, setResolvingFieldsWithAi] = useState(false)
  const [fieldResolutionError, setFieldResolutionError] = useState<string | null>(null)
  const [fieldResolutionNotice, setFieldResolutionNotice] = useState<FieldResolutionSummary | null>(null)
  const reviewFieldErrors = review?.decision_model?.field_resolution?.errors ?? []
  const previousExecution = useRef<{ code: string; execution: ExecutionInfo | null } | null>(null)
  const [activeTab, setActiveTab] = useState(() =>
    requestedTab && ['parsing-evidence', 'review', 'final'].includes(requestedTab) ? requestedTab : 'review')
  useEffect(() => {
    setActiveTab(requestedTab && ['parsing-evidence', 'review', 'final'].includes(requestedTab) ? requestedTab : 'review')
  }, [code, requestedTab])
  const [selectedDocumentId, setSelectedDocumentId] = useState<number | null>(null)
  const [selectedField, setSelectedField] = useState<{ docId: number; fieldKey: string; label: string } | null>(null)
  const [riskFilter, setRiskFilter] = useState<RiskFilter>('all')
  const [reviewActionsOpen, setReviewActionsOpen] = useState(false)
  const [taskDrawerOpen, setTaskDrawerOpen] = useState(false)
  const [focusedFindingId, setFocusedFindingId] = useState<string | null>(null)
  const [assistantCollapsed, setAssistantCollapsed] = useState(false)
  const [assistantExpanded, setAssistantExpanded] = useState(false)
  const [allRulesOpen, setAllRulesOpen] = useState(false)
  const [associationOpen, setAssociationOpen] = useState(false)
  const [assistantWidth, setAssistantWidth] = useState<number | string>('27%')
  useEffect(() => {
    const narrow = window.matchMedia('(max-width: 1180px)')
    if (narrow.matches) setAssistantCollapsed(true)
    const adapt = () => { if (narrow.matches) setAssistantCollapsed(true) }
    narrow.addEventListener('change', adapt)
    return () => narrow.removeEventListener('change', adapt)
  }, [])
  useEffect(() => {
    setSelectedDocumentId(null)
    setSelectedField(null)
    setRiskFilter('all')
    setFocusedFindingId(null)
    setTaskDrawerOpen(false)
    setReviewActionsOpen(false)
    setAssociationOpen(false)
    setAllRulesOpen(false)
  }, [code])
  useEffect(() => {
    if (reviewReadError) setReviewActionsOpen(true)
  }, [reviewReadError])
  const [processReportPreviewHtml, setProcessReportPreviewHtml] = useState<string | null>(null)
  const [processReportPreviewError, setProcessReportPreviewError] = useState<string | null>(null)
  const [processReportPreviewLoading, setProcessReportPreviewLoading] = useState(false)
  const reportRequest = useRef(0)
  const reportController = useRef<AbortController | null>(null)
  useEffect(() => () => {
    reportRequest.current += 1
    reportController.current?.abort()
  }, [code])
  const canReview = role === 'reviewer'
  const canEdit = role === 'operator'
  // 术语解释：命中索引用于规则说明文字的就地高亮；仅审核人员用到（卡片在右栏按 canReview 渲染）。
  const glossary = useGlossary()

  const checks = useChecks(code, displayName, message, reviewPending, reviewFindings, reviewVerified, reviewVersion, reviewLoaded, review?.review_version)
  const {
    detail,
    setDetail,
    results,
    loading,
    loadError,
    resultsError,
    acting,
    comment,
    setComment,
    mail,
    setMail,
    mailStale,
    includeAttachments,
    setIncludeAttachments,
    attachableDocs,
    downloadDoc,
    genMail,
    mailLanguage,
    setMailLanguage,
    downloadMail,
    copyMail,
    load,
    refreshResults,
    doReturn,
    doComplete,
  } = checks
  const taskReady = detail?.task_code === code && !loadError
  const reviewExecution = review?.execution ?? (detail?.task_code === code ? detail.execution : null) ?? null
  const reviewFailureCount = review?.is_current
    ? review.findings.filter(finding => finding.c1_review?.service_error).length : 0
  const serverProcessing = ['queued', 'running'].includes(reviewExecution?.status ?? '')

  const pdf = usePdfLocator(detail, message)
  const supp = useSupplement(code, (d, supplemented) => {
    setDetail(d)
    void refreshResults().catch(() => {})
    if (!supplemented) void loadReview(false, true)
    // 补件确认提交后查看材料；审核完成与否由 execution 展示。
    if (supplemented) setActiveTab('parsing-evidence')
  }, message, (accepted) => {
    setDetail(previous => previous?.task_code === code ? { ...previous, ...accepted } : previous)
    setActiveTab('parsing-evidence')
    void loadReview(false, true)
  }, reviewLoaded && detail?.status === 'need_supplement'
    ? review.current_supplement_digest ?? review.current_input_digest ?? '' : '')

  // 对象链路图 + 支付指令↔支持性材料匹配 + 节点状态灯
  const graph = useObjectGraph(detail, results)

  const canSupplement = !canReview && detail?.status === 'need_supplement'
  const reviewSummary = summarizeReview(reviewFindings, reviewLoaded, reviewVerified)
  const decisionHint = reviewSummary.hint
  const actionableFindings = reviewVerified
    ? reviewFindings.filter((finding) => finding.requires_resolution)
    : []
  const resolvedFindings = actionableFindings.filter((finding) => Boolean(finding.resolution)).length
  const resolutionProgress = actionableFindings.length
    ? Math.round((resolvedFindings / actionableFindings.length) * 100)
    : 0

  const downloadBusinessReport = async () => {
    const generation = pageGeneration.current
    try {
      const blob = await api.downloadBusinessReviewReport(code)
      if (!isCurrentPage(generation)) return
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `business-review-${code}.html`
      document.body.appendChild(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      message.success('审核报告已下载')
    } catch {
      // The shared API interceptor displays the server error.
    }
  }

  const downloadBusinessProcessReport = async () => {
    if (!processReportAvailable) return
    const generation = pageGeneration.current
    try {
      const blob = await api.downloadBusinessReviewProcessReport(code, { silent: true })
      if (!isCurrentPage(generation)) return
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `business-review-process-${code}.html`
      document.body.appendChild(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      message.success('审核过程报告已下载；报告含未决项，不构成审批结论')
    } catch (error) {
      const reason = await processReportErrorMessage(error)
      if (isCurrentPage(generation)) message.error(reason)
    }
  }

  const closeProcessReportPreview = () => {
    reportRequest.current += 1
    reportController.current?.abort()
    reportController.current = null
    setProcessReportPreviewHtml(null)
    setProcessReportPreviewError(null)
    setProcessReportPreviewLoading(false)
  }

  const previewBusinessProcessReport = async () => {
    const generation = pageGeneration.current
    if (!isCurrentPage(generation) || !processReportAvailable) return
    const request = ++reportRequest.current
    reportController.current?.abort()
    const controller = new AbortController()
    reportController.current = controller
    setProcessReportPreviewLoading(true)
    setProcessReportPreviewHtml(null)
    setProcessReportPreviewError(null)
    try {
      const blob = await api.downloadBusinessReviewProcessReport(code, { silent: true, signal: controller.signal })
      if (controller.signal.aborted || !isCurrentPage(generation) || request !== reportRequest.current) return
      const html = await blob.text()
      if (isCurrentPage(generation) && request === reportRequest.current) setProcessReportPreviewHtml(html)
    } catch (error) {
      if (controller.signal.aborted) return
      const reason = await processReportErrorMessage(error)
      if (isCurrentPage(generation) && request === reportRequest.current) {
        setProcessReportPreviewError(reason)
      }
    } finally {
      if (reportController.current === controller) reportController.current = null
      if (isCurrentPage(generation) && request === reportRequest.current) setProcessReportPreviewLoading(false)
    }
  }

  // 初始加载：详情和结果先并行，两路结束后自动读取业务审核。
  useEffect(() => {
    setSelectedDocumentId(null)
    void load(() => { void loadReview() }).catch(() => {})
  }, [code, load, loadReview])

  useEffect(() => {
    const execution = review?.execution ?? null
    if (!execution) return
    const previous = previousExecution.current
    previousExecution.current = { code, execution }
    if (previous?.code === code && previous.execution
      && (previous.execution.id !== execution.id
        || (['queued', 'running'].includes(previous.execution.status)
          && !['queued', 'running'].includes(execution.status)))) void load().catch(() => {})
  }, [code, review?.execution, load])

  // ======= Tab 1：规则审核结果 =======
  // 字段更正由经办人操作，复核人查看原件与结果。
  const [editRow, setEditRow] = useState<{
    docId: number
    fieldKey: string
    label: string
  } | null>(null)
  const [editValue, setEditValue] = useState('')
  const [savingEdit, setSavingEdit] = useState(false)
  const inlineCommand = useRef<symbol | null>(null)
  useEffect(() => {
    setEditRow(null); setEditValue(''); setSavingEdit(false)
    inlineCommand.current = null
    setRefreshingParsing(false); setResolvingFieldsWithAi(false)
    setFieldResolutionError(null); setFieldResolutionNotice(null)
    reportRequest.current += 1
    setProcessReportPreviewHtml(null); setProcessReportPreviewError(null); setProcessReportPreviewLoading(false)
  }, [code])

  const openEdit = (row: RowData) => {
    const s = row.source
    if (!s?.doc_id || !s?.field_key) {
      message.info('该行无法定位到具体单据字段，暂不支持编辑')
      return
    }
    setEditRow({ docId: s.doc_id, fieldKey: s.field_key, label: row.label })
    setEditValue(serializeFieldValue(row.value))
  }

  const serializeFieldValue = (value: unknown) => {
    if (value != null && typeof value === 'object') return JSON.stringify(value, null, 2)
    return value == null ? '' : String(value)
  }

  const parseFieldValue = (value: string): unknown => {
    const trimmed = value.trim()
    if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
      try { return JSON.parse(trimmed) } catch { /* keep as text until backend validation */ }
    }
    return value
  }

  const fieldSource = (document: DocumentOut, key: string, machineSource?: FieldSource | null) => {
    const decision = document.field_decisions?.[key]
    if (decision) return decision.source ?? document.field_sources?.[key] ?? null
    const edited = Array.isArray(document.fields?._field_edits)
      && document.fields._field_edits.some((edit: { field_key?: string }) => edit.field_key === key)
    if (edited && !document.field_sources?.[key]) return null
    return document.field_sources?.[key] ?? machineSource ?? null
  }

  const saveEdit = async () => {
    const generation = pageGeneration.current
    if (!editRow || !isCurrentPage(generation)) return
    setSavingEdit(true)
    let accepted = false
    try {
      const updated = await api.updateDocFields(code, editRow.docId, [
        { field_key: editRow.fieldKey, value: parseFieldValue(editValue) },
      ])
      if (!isCurrentPage(generation)) return
      accepted = true
      setDetail(updated) // 后端已自动重跑核对
      setEditRow(null)
      const [rows, snapshot] = await Promise.all([refreshResults(), loadReview(false, true)])
      if (isCurrentPage(generation)) {
        if (rows && snapshot) message.success('字段已保存，请查看后台审核状态')
        else message.warning('字段已保存，审核状态暂未刷新；请刷新查看，勿重复保存。')
      }
    } catch {
      if (!isCurrentPage(generation)) return
      await refreshSnapshot(true)
      if (!isCurrentPage(generation)) return
      message.warning(accepted ? '字段已保存，部分状态暂未刷新；请刷新查看，勿重复保存。'
        : '字段保存响应未确认，已尝试读取最新结果；未重复提交，请核对后再操作。')
    } finally {
      if (isCurrentPage(generation)) setSavingEdit(false)
    }
  }

  /** 核对面板里就地改完值后提交：先存新值（后端会自动重跑核对），再按原口径尝试确认。
   *  以前是先弹窗写"文件里的原始值"再保存，列表里显示的却是整理成人话的版本，两边对不上；
   *  现在值和显示就在同一处，存下去的就是看到的。 */
  const saveFieldAndConfirm = async (document: DocumentOut, row: FieldRow, value: unknown) => {
    const generation = pageGeneration.current
    if (!isCurrentPage(generation)) throw new Error('TASK_CHANGED')
    // Returning success for a blocked save would make the child delete its draft.
    if (inlineCommand.current) throw new Error('FIELD_SAVE_IN_PROGRESS')
    const operation = Symbol()
    inlineCommand.current = operation
    let accepted = false
    try {
      const updated = await api.updateDocFields(code, document.id, [{ field_key: row.key, value }])
      if (!isCurrentPage(generation)) return
      accepted = true
      setDetail(updated)
      const refreshed = await Promise.all([refreshResults(), loadReview(false, true)])
        .then(([rows, snapshot]) => rows != null && snapshot != null, () => false)
      if (!isCurrentPage(generation)) return
      if (refreshed) message.success('新值已保存；核实状态与后台审核结果分别显示')
      else message.warning('字段已保存，部分状态暂未刷新；请刷新查看。')
      const fresh = updated.documents.find((item) => item.id === document.id) ?? document
      await confirmParsedField(fresh, row)
    } catch {
      if (!isCurrentPage(generation)) return
      await refreshSnapshot(true)
      if (!isCurrentPage(generation)) return
      message.warning(accepted ? '新值已保存，后续核实或状态刷新未完成；请刷新查看。'
        : '字段保存响应未确认，已尝试读取最新结果；未重复提交，请核对后再操作。')
      if (!accepted) throw new Error('FIELD_SAVE_UNCONFIRMED')
    } finally {
      if (inlineCommand.current === operation) inlineCommand.current = null
    }
  }

  const confirmParsedField = async (document: DocumentOut, row: FieldRow) => {
    const generation = pageGeneration.current
    if (!isCurrentPage(generation)) return
    const source = fieldSource(document, row.key, row.machine.source)
    if (!source?.page || !source.bbox) {
      message.warning('缺少有效原文定位信息，暂无法确认该值')
      return
    }
    let accepted = false
    try {
      const current = document.fields?.[row.key]
      if (current == null || current === '') {
        message.warning('当前尚无已保存的工作值，候选保持待核实。可在字段编辑中查改，不影响初审及含未决报告。')
        return
      }
      const updated = await api.verifyDocumentFields(code, document.id, [{
        field_key: row.key,
        status: 'confirmed',
        basis_note: '已在原件证据中核对',
        source_ref: `第${source.page}页 ${source.bbox.join(',')}`,
      }])
      if (!isCurrentPage(generation)) return
      accepted = true
      setDetail(updated)
      const [rows, snapshot] = await Promise.all([refreshResults(), loadReview(false, true)])
      if (isCurrentPage(generation)) {
        if (rows && snapshot) message.success('字段核实已记录，请查看后台审核状态')
        else message.warning('字段核实已记录，审核状态暂未刷新；请刷新查看，勿重复确认。')
      }
    } catch {
      if (!isCurrentPage(generation)) return
      await refreshSnapshot(true)
      if (isCurrentPage(generation)) message.warning(accepted
        ? '字段核实已记录，部分状态暂未刷新；请刷新查看，勿重复确认。'
        : '字段核实响应未确认，已尝试读取最新结果；未重复提交。')
    }
  }

  const refreshSnapshot = async (afterChange = false) => {
    const generation = pageGeneration.current
    if (!isCurrentPage(generation)) return
    setRefreshingParsing(true)
    try {
      const [fresh, snapshot] = await Promise.all([load(), loadReview(false, afterChange)])
      if (isCurrentPage(generation) && fresh && snapshot && !afterChange) message.success('已读取最新字段与审核状态')
    } catch {
      // Shared API interceptor displays the server error.
    } finally {
      if (isCurrentPage(generation)) setRefreshingParsing(false)
    }
  }

  const resolveFieldsWithAi = async (documentId?: number) => {
    const generation = pageGeneration.current
    if (!isCurrentPage(generation) || resolvingFieldsWithAi || refreshingParsing || serverProcessing) return
    setFieldResolutionError(null)
    setFieldResolutionNotice(null)
    setResolvingFieldsWithAi(true)
    let accepted = false
    try {
      const response = await api.refreshParsing(code, documentId != null ? { documentId } : undefined)
      if (!isCurrentPage(generation)) return
      accepted = true
      setDetail(response.task)
      const [rows, snapshot] = await Promise.all([refreshResults(), loadReview(false, true)])
      if (!isCurrentPage(generation)) return
      if (!rows || !snapshot) {
        setFieldResolutionError('字段处理接口已返回，审核状态暂未刷新；请刷新任务核对结果，勿重复提交。')
        return
      }
      if (response.status === 'queued' || ['queued', 'running'].includes(response.execution?.status ?? '')) {
        message.info('字段处理请求已接收，请查看服务端执行状态')
        return
      }
      const summary = summarizeFieldResolution(documentId == null ? response : {
        ...response, task: { ...response.task, documents: response.task.documents.filter(doc => doc.id === documentId) },
      })
      setFieldResolutionNotice(summary)
      if (summary.outcome === 'success') message.success(summary.message)
      else if (summary.outcome === 'partial_failure') message.warning(summary.message)
      else message.error(summary.message)
    } catch (error) {
      if (!isCurrentPage(generation)) return
      if (accepted) {
        setFieldResolutionError('字段处理接口已返回，部分状态暂未刷新；请刷新任务核对结果，勿重复提交。')
        return
      }
      if (axios.isAxiosError(error) && ['ECONNABORTED', 'ETIMEDOUT'].includes(error.code || '')) {
        await refreshSnapshot(true)
        if (!isCurrentPage(generation)) return
        setFieldResolutionError('AI 补全等待超时；服务可能仍在处理，请刷新任务查看结果后再决定是否重试。')
      } else {
        setFieldResolutionError(apiErrorMessage(error, '字段处理未完成，请刷新任务核对当前状态。'))
      }
    } finally {
      if (isCurrentPage(generation)) setResolvingFieldsWithAi(false)
    }
  }

  const detailColumns: ColumnsType<RowData> = [
    { title: '项目', dataIndex: 'label', width: 180 },
    {
      title: '值',
      dataIndex: 'value',
      render: (v: string, row) => {
        const editable = canEdit && !!(row.source?.doc_id && row.source?.field_key)
        return (
          <span className="rule-value-cell">
            <span className={row.flag === 'bad' ? 'badvalue' : undefined}>{v}</span>
            {editable && (
              <Tooltip title="更正该字段抓取值">
                <Button
                  type="text"
                  size="small"
                  icon={<EditOutlined />}
                  className="rule-edit-btn"
                  onClick={() => openEdit(row)}
                />
              </Tooltip>
            )}
          </span>
        )
      },
    },
    {
      title: '原文定位',
      width: 120,
      align: 'center',
      render: (_, row) =>
        row.source?.pdf_file ? (
          <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => pdf.locateRow(row.source)}>
            定位原文
          </Button>
        ) : (
          <span className="muted">—</span>
        ),
    },
  ]

  // 各类核对集中展示；按材料筛选时保留缺少关联元数据的全案规则。
  const selectedMaterial = detail?.documents.find((doc) => doc.id === selectedDocumentId)
  const persistedFieldErrors = [
    ...reviewFieldErrors,
    ...(selectedMaterial ? [selectedMaterial] : detail?.documents ?? []).flatMap(doc =>
      doc.fields?._parsing_current?.field_resolution?.errors ?? []),
  ]
  const fieldRecognitionFailed = !!fieldResolutionError
    || !!fieldResolutionNotice && fieldResolutionNotice.outcome !== 'success'
    || persistedFieldErrors.length > 0
    || (selectedMaterial ? [selectedMaterial] : detail?.documents ?? []).some(doc => Object.values(
      doc.fields?._parsing_current?.fields ?? {},
    ).some((entry: any) => (entry.machine?.issues ?? []).some((issue: string) => issue.startsWith('SDK_FIELD_RESOLUTION_'))))
  // One displayed conclusion per detail: C1 uses the original calculation as
  // input and the current persisted review supplies the actual initial verdict.
  const currentFindings = new Map(reviewVerified ? reviewFindings.map(f => [f.rule_id, f]) : [])
  const currentChecks = results.map(r => {
    const finding = currentFindings.get(r.rule_id)
    if (!finding?.c1_review) return r
    const status = ({ pass: 'pass', fail: 'fail', needs_review: 'warn', not_applicable: 'skip' } as const)[finding.status]
    return { ...r, status, why: finding.why,
      suggestion: Array.isArray(finding.reminder) ? finding.reminder.join('；') : finding.reminder ?? '' }
  })
  const findingsInScope = review ? findingsForScopeWithChecks(review.findings, currentChecks, selectedField
    ? { docId: selectedField.docId, fieldKey: selectedField.fieldKey }
    : selectedMaterial ? { docId: selectedMaterial.id } : {}) : []
  const scopedRuleIds = new Set(findingsInScope.map(finding => finding.rule_id))
  const visibleChecks = selectedMaterial ? currentChecks.filter((rule) => {
    const sources = rule.detail.map(row => row[3]).filter((source): source is FieldSource => Boolean(source && typeof source === 'object'
      && (source.doc_id != null || source.doc_code)))
    if (sources.length) return sources.some(source => source.doc_id === selectedMaterial.id
      || source.doc_code === selectedMaterial.doc_code) || scopedRuleIds.has(rule.rule_id)
    // Type metadata only scopes the original rule list; it never establishes finding risk.
    return scopedRuleIds.has(rule.rule_id) || rule.doc1_type === selectedMaterial.type_code
      || rule.doc2_type === selectedMaterial.type_code || (!rule.doc1_type && !rule.doc2_type)
  }) : currentChecks
  const fieldRelatedChecks = selectedField ? visibleChecks.filter((rule) => scopedRuleIds.has(rule.rule_id) || rule.detail.some((row) => {
    const source = row[3]
    return source && typeof source === 'object'
      && (source as FieldSource).doc_id === selectedField.docId
      && (source as FieldSource).field_key === selectedField.fieldKey
  })) : visibleChecks

  // 明细规则表里一个「规则序号」可含多条明细（如规则 11 有 6 条），
  // 页面上一行对应一个规则序号，同序号的明细收进该行的展开区。
  // 优先级：不通过 > 提示 > 通过 > 不适用。
  // 「不适用」排在「通过」之后——同组里一条通过、一条移交专项（不适用）时，
  // 这行应显示通过，否则通过结论会被不适用的明细掩盖。
  const STATUS_RANK: Record<string, number> = { fail: 3, warn: 2, pass: 1, skip: 0 }
  type RuleNoGroup = {
    key: string
    no: number
    name: string
    dimension: string
    status: string
    items: CheckResult[]
  }
  const groupByRuleNo = (items: CheckResult[]): RuleNoGroup[] => {
    const groups = new Map<string, RuleNoGroup>()
    for (const r of items) {
      const key = r.rule_no > 0 ? `no-${r.rule_no}` : `one-${r.rule_id}`
      let g = groups.get(key)
      if (!g) {
        g = {
          key,
          no: r.rule_no || 0,
          name: (r.rule_no > 0 && r.rule_no_name) || r.rule_name,
          dimension: r.dimension,
          status: r.status,
          items: [],
        }
        groups.set(key, g)
      }
      g.items.push(r)
      // 一行取组内最严重的判定：不通过 > 提示 > 通过 > 不适用
      if ((STATUS_RANK[r.status] ?? 0) > (STATUS_RANK[g.status] ?? 0)) g.status = r.status
    }
    return [...groups.values()]
      .sort((a, b) => (a.no || 999) - (b.no || 999))
      .map((g) => ({ ...g, items: g.items.slice().sort((a, b) => (a.sub_no || 0) - (b.sub_no || 0)) }))
  }

  const currentRiskFindings = reviewVerified
    ? findingsInScope.filter(finding => finding.rule_id !== 'PARSING_READY')
    : []
  const riskCounts = countRisks(currentRiskFindings)
  const visibleRiskFindings = findingsForRisk(findingsInScope, riskFilter, reviewVerified)
  const riskFilteredChecks = riskFilter === 'all' ? fieldRelatedChecks
    : fieldRelatedChecks.filter(check => {
      const findings = currentRiskFindings.filter(finding => finding.rule_id === check.rule_id)
      return riskFilter === 'unrated' ? !findings.length || findings.some(finding => !findingRisk(finding))
        : findings.some(finding => findingRisk(finding) === riskFilter)
    })
  const ruleGroups = groupByRuleNo(riskFilteredChecks)
  const relatedFindings = visibleRiskFindings
  const visibleReview = review ? {
    ...review,
    findings: relatedFindings,
    advisories: Object.fromEntries(Object.entries(review.advisories ?? {}).filter(([id]) =>
      relatedFindings.some((finding) => finding.finding_id === id))),
  } : null

  // 统计按规则序号计；解析提示仍展示，单独列出数量。
  const numberedGroups = ruleGroups.filter((g) => g.no > 0)
  const countedGroups = numberedGroups
  const findingsForRule = (ruleIds: string[]) => currentRiskFindings.filter(finding => ruleIds.includes(finding.rule_id))
  const renderRuleVerdict = (ruleIds: string[], fallbackStatus: string) => {
    const findings = findingsForRule(ruleIds)
    const risk = highestRisk(findings)
    const statuses = findings.map(finding => ({ pass: 'pass', fail: 'fail', needs_review: 'warn', not_applicable: 'skip' } as const)[finding.status])
    const status = statuses.length
      ? statuses.reduce((highest, next) => STATUS_RANK[next] > STATUS_RANK[highest] ? next : highest)
      : fallbackStatus
    const hasExecutionError = findings.some(finding => Boolean(aiExecutionError(finding)))
    const label = hasExecutionError && status !== 'fail' ? 'AI执行失败'
      : status === 'warn' ? '待核实' : checkText(status)
    return <Tag className={risk ? `rule-risk-tag risk-${risk}` : undefined}
      color={checkType(hasExecutionError && status !== 'fail' ? 'warn' : status)}>
      {label}{risk ? ` · ${riskLabels[risk]}` : ''}
    </Tag>
  }
  const selectMaterial = (document: DocumentOut | null) => {
    setSelectedDocumentId(document?.id ?? null)
    setSelectedField(null)
    setFocusedFindingId(null)
  }
  const showReview = (finding?: BusinessReviewFinding) => {
    selectMaterial(null)
    setRiskFilter('all')
    setActiveTab('review')
    setReviewActionsOpen(true)
    setFocusedFindingId(finding?.finding_id ?? null)
    setTaskDrawerOpen(false)
    window.setTimeout(() => document.getElementById(finding
      ? `business-finding-${finding.finding_id}` : 'task-review-actions')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }), 0)
  }
  const selectField = (document: DocumentOut, fieldKey: string, label: string) => {
    setSelectedDocumentId(document.id)
    setSelectedField({ docId: document.id, fieldKey, label })
    setFocusedFindingId(null)
    setRiskFilter('all')
    setActiveTab('review')
    window.setTimeout(() => window.document.getElementById('task-review-panel')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }), 0)
  }

  // 分组沿用「文件配对」口径：取该规则序号内第一条跨文件明细的配对作为组标签；
  // 全部为单文件（或缺少材料类型）的规则序号归入「其他交叉核对」。
  const comparisonGroups = new Map<string, RuleNoGroup[]>()
  const orphanGroups: RuleNoGroup[] = []
  for (const g of ruleGroups) {
    const paired = g.items.find((r) => r.doc1_type && r.doc2_type)
    if (paired) {
      // 同一对文件不论比对方向都归一组，避免「A ↔ B」和「B ↔ A」重复出现
      const [left, right] = [paired.doc1_type ?? '', paired.doc2_type ?? ''].sort()
      const label = `${typeLabel(left)} ↔ ${typeLabel(right)}`
      comparisonGroups.set(label, [...(comparisonGroups.get(label) ?? []), g])
    } else {
      orphanGroups.push(g)
    }
  }

  const renderSubRule = (r: CheckResult, index: number, count: number) => (
    <div className="sub-rule" key={r.rule_id}>
      <div className="sub-rule-head">
        {count > 1 && <span className="sub-rule-number">（{index + 1}）</span>}
        <span className="rname">{r.rule_name}</span>
        {renderRuleVerdict([r.rule_id], r.status)}
      </div>
      {r.why && !(reviewVerified && relatedFindings.some(finding => finding.rule_id === r.rule_id)) && (
        <div className="why">
          <strong>判定说明：</strong>
          {/* 就地高亮说明文字里的专业术语（点击/悬浮查看释义）；仅审核人员启用。 */}
          {canReview ? <GlossaryText as="span" text={r.why} index={glossary} /> : r.why}
        </div>
      )}
      {r.detail?.length > 0 && (
        <Table<RowData>
          columns={detailColumns}
          dataSource={toRows(r.detail)}
          size="small"
          bordered
          pagination={false}
          style={{ margin: '8px 0' }}
        />
      )}
      {r.suggestion && !(reviewVerified && relatedFindings.some(finding => finding.rule_id === r.rule_id)) && (
        <div className="sug">
          <strong>处理建议：</strong>
          {canReview ? <GlossaryText as="span" text={r.suggestion} index={glossary} /> : r.suggestion}
        </div>
      )}
      {review && relatedFindings.some(finding => finding.rule_id === r.rule_id) && <BusinessReviewPanel
        inline
        existingSources={toRows(r.detail).map(row => row.source).filter((source): source is FieldSource => validReviewLocation(source))}
        code={code}
        review={{ ...review, findings: relatedFindings.filter(finding => finding.rule_id === r.rule_id) }}
        loading={reviewLoading}
        onRefresh={loadReview}
        documents={detail?.documents ?? []}
        canReview={canReview && taskReady && detail?.status !== 'completed'}
        onLocate={pdf.locateRow}
        onReviewChanged={applyReview}
      />}
    </div>
  )

  const renderRuleChecks = (groups: RuleNoGroup[]) => groups.length ? (
    <Collapse accordion className="task-numbered-rules" key={focusedFindingId ?? 'rules'}
      defaultActiveKey={groups.filter(group => group.items.some(item => relatedFindings.some(finding =>
        finding.finding_id === focusedFindingId && finding.rule_id === item.rule_id))).map(group => group.key)}
      items={groups.map((g) => ({
        key: g.key,
        label: (
          <span>
            {renderRuleVerdict(g.items.map(item => item.rule_id), g.status)}
            <span className="rname">{g.name}</span>
            <span className="rule-dimension">
              {DIMENSION_NAME[g.dimension]}
            </span>
            {g.items.length > 1 && <span className="muted" style={{ marginLeft: 8 }}>{g.items.length} 条明细</span>}
          </span>
        ),
        children: <div className="sub-rules">
          {g.items.map((item, index) => renderSubRule(item, index, g.items.length))}
        </div>,
      }))}
    />
  ) : <Empty description="暂无对应检查结果" />

  const materialTree = (
        <aside className="task-reference-materials" aria-label="客户与材料">
          <Card title="客户与材料" size="small" loading={loading}>
            <h3>{detail?.customer_name || detail?.borrower || '客户待核实'}</h3>
            <p className="muted">客户号：{detail?.customer_no || '待关联'}</p>
            <MaterialSidebar documents={detail?.documents ?? []} nodes={graph.nodes} supports={graph.supports}
              selectedId={selectedDocumentId} onSelect={selectMaterial}
              onOpenOriginal={(document: DocumentOut) => pdf.viewDoc(document.id)}
              findings={reviewVerified ? reviewFindings : []} current={reviewVerified}
              checks={currentChecks}
              onSelectAll={() => { selectMaterial(null); setRiskFilter('all') }} />
          </Card>
        </aside>
  )

  const rulesTab = (
    <>
      <div className="workbench-review-overview">
        <div className="task-reference-overview">
          <TaskBusinessOverview detail={detail} selectedDocumentId={selectedDocumentId}
            selectedField={selectedField} review={review} checks={currentChecks} loading={loading}
            onSelectField={selectField} onSelectDocument={selectMaterial} onViewDocument={pdf.viewDoc}
            onLocateEvidence={pdf.locateRow}
            onSelectFinding={(id) => { setAllRulesOpen(true); showReview(reviewFindings.find(item => item.finding_id === id)) }} />
        </div>
      </div>
      <Collapse className="workbench-rule-details" activeKey={allRulesOpen ? ['all-rules'] : []}
        onChange={(keys) => setAllRulesOpen(keys.includes('all-rules'))}
        items={[{ key: 'all-rules', label: '全部规则与字段比较', children: <>
      {(selectedMaterial || selectedField) && <div className="selected-material-head">
        <Tag color="blue" className="selected-material-tag">{selectedField
          ? `关联字段：${selectedField.label}`
          : `正在审核：${typeLabel(selectedMaterial!.type_code)} · ${selectedMaterial!.doc_code}`}</Tag>
        {selectedField && <Button size="small" onClick={() => setSelectedField(null)}>返回当前材料核对</Button>}
        {selectedMaterial && <Button size="small" onClick={() => { setSelectedDocumentId(null); setSelectedField(null) }}>显示全案核对</Button>}
      </div>}
      <div className="risk-filter-bar review-risk-tools" role="group" aria-label="按 AI 风险筛选规则">
        {([{ key: 'all', label: '全部' }, { key: 'high', label: '高风险' }, { key: 'medium', label: '中风险' },
          { key: 'low', label: '低风险' }, { key: 'unrated', label: '待判定' }] as const).map(option => (
          <Button key={option.key} size="small" type={riskFilter === option.key ? 'primary' : 'default'}
            disabled={option.key !== 'all' && !reviewVerified}
            aria-pressed={riskFilter === option.key}
            onClick={() => setRiskFilter(option.key)}>
            {option.label}{option.key === 'all' ? ` ${currentRiskFindings.length}`
              : ` ${reviewVerified ? riskCounts[option.key] ?? 0 : '—'}`}
          </Button>
        ))}
        <span className="review-rule-count">显示 {countedGroups.length} 组 · {countedGroups.reduce((count, group) => count + group.items.length, 0)} 条
          {ruleGroups.length > numberedGroups.length && ` · ${ruleGroups.length - numberedGroups.length} 项提示`}
        </span>
      </div>
      {!comparisonGroups.size && !orphanGroups.length && <Empty description="暂无交叉核对结果" />}
      {[...comparisonGroups]
        .sort(([, left], [, right]) => (left[0]?.no ?? 999) - (right[0]?.no ?? 999))
        .map(([label, groups]) => (
          <section key={label} className="comparison-group">
            <h3>{label} <Tag>{groups.length} 项</Tag></h3>
            {renderRuleChecks(groups)}
          </section>
        ))}
      {orphanGroups.length > 0 && <section className="comparison-group">
        <h3>其他核对 <Tag>{orphanGroups.length} 项</Tag></h3>
        {renderRuleChecks(orphanGroups)}
      </section>}
      </> }]} />
    </>
  )

  const reviewTab = (
    <section className="review-rules-column" aria-label="规则核对">
      {rulesTab}
      <div id="task-review-actions">
      <Collapse className="review-actions-summary" activeKey={reviewActionsOpen ? ['review-actions'] : []}
        onChange={(keys) => setReviewActionsOpen(Array.isArray(keys) ? keys.includes('review-actions') : keys === 'review-actions')}
        items={[{
        key: 'review-actions',
        label: <span>审核结论、证据与处置{reviewReadError ? ' · 读取失败'
          : relatedFindings.some(findingNeedsAction) ? ` · 当前范围 ${relatedFindings.filter(findingNeedsAction).length} 项待处置` : ''}</span>,
        children: <>
          <BusinessReviewPanel
            code={code}
            review={visibleReview}
            findingIds={relatedFindings.filter(finding => !riskFilteredChecks.some(check => check.rule_id === finding.rule_id))
              .map(finding => finding.finding_id)}
            loading={reviewLoading}
            onRefresh={loadReview}
            documents={detail?.documents ?? []}
            canReview={canReview && taskReady && detail?.status !== 'completed'}
            onProcessingFinished={async () => { await load() }}
            onLocate={pdf.locateRow}
            onReviewChanged={applyReview}
            focusFindingId={focusedFindingId}
          />
        </>,
      }]} />
      </div>
    </section>
  )

  // ======= Tab 3：最终结果 =======
  const attachColumns: ColumnsType<DocumentOut> = [
    { title: '单据号', dataIndex: 'doc_code', width: 150 },
    { title: '类型', render: (_, row) => typeLabel(row.type_code), width: 120 },
    {
      title: '原件',
      width: 90,
      align: 'center',
      render: (_, row) => (row.pdf_file ? <Tag color="success">PDF</Tag> : <Tag>无</Tag>),
    },
    {
      title: '操作',
      width: 170,
      align: 'center',
      render: (_, row) =>
        row.pdf_file ? (
          <Space size={4}>
            <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => pdf.viewDoc(row.id)}>
              查看
            </Button>
            <Button type="link" size="small" icon={<DownloadOutlined />} onClick={() => downloadDoc(row)}>
              下载
            </Button>
          </Space>
        ) : (
          <span className="muted">—</span>
        ),
    },
  ]

  const finalTab = (
    <>
    <p className="muted">整案回复邮件 · 材料选择不改变邮件范围</p>
    <Row gutter={16}>
        <Col span={24}>
          <Card size="small" title="回复邮件草稿">
            <Alert type="info" showIcon style={{ marginBottom: 16 }} message="草稿预览 · 不自动发送"
              description="当前为本页草稿预览，尚未接入正式邮件的共享保存和复核。经办人可编辑，复核人只读；未修改的草稿随审核版本更新。" />
            {mailStale && <Alert type="warning" showIcon style={{ marginBottom: 16 }}
              message="审核版本已变化，当前草稿未对应最新结果"
              description="已保留人工编辑内容；请对照当前审核结果，保存需要的修改后重新生成草稿。" />}
            <p className="muted">草稿依据：{mail.reviewVersion?.status === 'recorded'
              ? `审核记录 #${mail.reviewVersion.run_id}；${mail.reviewVersion.rule_snapshot_status === 'recorded' ? '已记录规则版本' : '规则版本未记录或无效'}`
              : '审核版本未记录'}</p>
            {canEdit && <Space wrap style={{ marginBottom: 16 }}>
              <span>邮件形式</span>
              <Select aria-label="邮件形式" value={mailLanguage} style={{ width: 180 }}
                options={[{ value: 'en', label: '英文客户澄清邮件' }, { value: 'zh', label: '中文内部反馈' }]}
                onChange={setMailLanguage} />
              <span className="muted">切换后点击重新生成草稿</span>
            </Space>}
            <Form labelCol={{ flex: '72px' }} labelAlign="left">
              <Form.Item label="收件人">
                <Input readOnly={!canEdit} aria-label="邮件收件人" placeholder="请填写并核对实际收件人" value={mail.to} onChange={(e) => setMail({ ...mail, to: e.target.value })} />
              </Form.Item>
              <Form.Item label="主题">
                <Input readOnly={!canEdit} aria-label="邮件主题" value={mail.subject} onChange={(e) => setMail({ ...mail, subject: e.target.value })} />
              </Form.Item>
              <Form.Item label="正文">
                <Input.TextArea
                  aria-label="邮件正文"
                  readOnly={!canEdit}
                  value={mail.body}
                  rows={14}
                  onChange={(e) => setMail({ ...mail, body: e.target.value })}
                />
              </Form.Item>
            </Form>
            <div style={{ textAlign: 'right' }}>
              <Space wrap>
                <Button icon={<DownloadOutlined />} onClick={downloadMail}>下载邮件草稿 .eml</Button>
                {canEdit && <Button icon={<ReloadOutlined />} onClick={() => Modal.confirm({
                  title: '重新生成将替换当前主题和正文', content: '收件人会保留；请先保存需要保留的手工修改。',
                  okText: '替换草稿', cancelText: '取消', onOk: genMail,
                })}>
                  重新生成草稿
                </Button>}
                <Button type="primary" icon={<SendOutlined />} onClick={() => void copyMail()}>
                  复制邮件内容
                </Button>
              </Space>
            </div>
          </Card>

          <Card
            size="small"
            style={{ marginTop: 16 }}
            title={
              <div className="attach-head">
                <span>
                  <PaperClipOutlined style={{ verticalAlign: -2 }} /> 附件原文（手动添加）
                </span>
                <Checkbox
                  checked={includeAttachments}
                  disabled={!canEdit}
                  onChange={(e) => setIncludeAttachments(e.target.checked)}
                >
                  生成时列出拟附材料清单
                </Checkbox>
              </div>
            }
          >
            {!detail?.documents?.length ? (
              <Empty description="本任务暂无单据" imageStyle={{ height: 60 }} />
            ) : (
              <Table
                rowKey="id"
                columns={attachColumns}
                dataSource={detail.documents}
                size="small"
                bordered
                pagination={false}
              />
            )}
            <p className="attach-tip">
              共 {attachableDocs.length} 份可随附原件。回复邮件时请将上述 PDF 作为附件一并发送给经办人。
            </p>
          </Card>
        </Col>

      <Col span={24} style={{ marginTop: 16 }}>
        <Card size="small" title="审核决定">
          {canReview ? (
            <>
              <Alert
                type={decisionHint.type}
                showIcon
                style={{ marginBottom: 14 }}
                message={decisionHint.message}
              />
              <Input.TextArea
                value={comment}
                rows={4}
                placeholder="审核意见 / 补件说明（将同步给经办人）"
                style={{ marginBottom: 12 }}
                onChange={(e) => setComment(e.target.value)}
              />
              <Button
                danger
                type="primary"
                style={{ width: '100%', marginBottom: 10 }}
                icon={<RollbackOutlined />}
                loading={acting}
                disabled={acting || !taskReady || detail?.status === 'completed' || detail?.status === 'need_supplement'}
                onClick={() => void doReturn()}
              >
                退回补件（催促经办人）
              </Button>
              <Button
                type="primary"
                style={{ width: '100%', background: 'var(--green)', borderColor: 'var(--green)' }}
                icon={<CheckOutlined />}
                loading={acting}
                disabled={acting || !taskReady || !reviewSummary.available || detail?.status === 'completed' || reviewPending > 0}
                onClick={() => Modal.confirm({ title: '提交审核通过并归档', content: '后端将再次校验权限、审核版本、硬规则和必需证据，并留下审核记录。', okText: '确认提交', cancelText: '取消', onOk: doComplete })}
              >
                审核通过，归档
              </Button>
            </>
          ) : canSupplement ? (
            <>
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 14 }}
                message="请根据退回意见准备补件。上传只识别材料，点击“确认提交并开始审核”后才启动审核。"
              />

              {detail?.review_comment && (
                <Card
                  size="small"
                  style={{ marginBottom: 14 }}
                  title={
                    <span>
                      <RollbackOutlined style={{ verticalAlign: -2 }} /> 审核人退回意见
                    </span>
                  }
                >
                  <div className="supp-comment">{detail.review_comment}</div>
                </Card>
              )}

              <Card
                size="small"
                style={{ marginBottom: 14 }}
                title={
                  <span>
                    <PaperClipOutlined style={{ verticalAlign: -2 }} /> 补充文件
                  </span>
                }
              >
                {!supp.inputDigest && (
                  <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="当前材料版本未取得，请刷新后再操作。" />
                )}
                <SupplementDocuments code={code} existing={detail?.documents ?? []}
                  disabled={supp.supping} autoParse
                  onChange={supp.setSuppDocuments} onBusy={supp.setParsing} onSource={pdf.locateRow} />
              </Card>

              <Collapse style={{ marginBottom: 12 }} items={[{
                key: 'existing-fields', label: '可选：更正已有材料字段',
                children: detail!.documents.map(d => <div key={d.id}>
                  <Tag>{d.doc_code}</Tag>
                  {Object.entries(d.fields).filter(([key, value]) => !key.startsWith('_')
                    && (value == null || typeof value !== 'object')).map(([key, value]) =>
                    <Form.Item key={key} label={key}>
                      {typeof value === 'boolean' ? <Select disabled={supp.supping}
                        value={supp.fieldVal(d.doc_code, key, value)}
                        options={[{ value: 'true', label: '是' }, { value: 'false', label: '否' }]}
                        onChange={v => supp.setField(d.doc_code, key, v === 'true')} />
                        : <Input disabled={supp.supping} value={supp.fieldVal(d.doc_code, key, value)}
                          onChange={e => supp.setField(d.doc_code, key, e.target.value)} />}
                    </Form.Item>)}
                </div>),
              }]} />

              <Input.TextArea
                value={supp.suppNote}
                disabled={supp.supping}
                rows={3}
                placeholder="补件说明（可空；可记录本次补充或更正内容）"
                style={{ marginBottom: 12 }}
                onChange={(e) => supp.setSuppNote(e.target.value)}
              />
              <Button
                type="primary"
                style={{ width: '100%' }}
                icon={<SendOutlined />}
                loading={supp.supping}
                disabled={!supp.inputDigest || supp.supping || supp.parsing}
                onClick={() => void supp.doSupplement()}
              >
                确认提交并开始审核
              </Button>
            </>
          ) : (
            <Result
              status={detail?.status === 'completed' ? 'success' : 'info'}
              title={statusText(detail?.status || '', role)}
              subTitle={
                detail?.status === 'completed' ? '任务已审核通过并归档' : '审核进行中，请等待审核人处理'
              }
            />
          )}
        </Card>
      </Col>
    </Row>
    </>
  )

  const processReportPreview = (
    <Modal title="审核过程报告（含未决项）" open={processReportPreviewLoading || !!processReportPreviewHtml || !!processReportPreviewError}
      onCancel={closeProcessReportPreview} footer={null} width="min(1200px, 92vw)" destroyOnHidden>
      {processReportPreviewLoading
        ? <Spin tip="正在读取审核过程报告，可关闭停止等待"><div style={{ minHeight: 160 }} /></Spin>
        : processReportPreviewError
        ? <Alert type="error" showIcon message={processReportPreviewError} />
        : processReportPreviewHtml
          ? <iframe title="审核过程报告预览" srcDoc={processReportPreviewHtml} sandbox=""
              style={{ width: '100%', height: '70vh', border: 0 }} />
          : <Alert type="info" showIcon message="正在加载审核过程报告……" />}
    </Modal>
  )

  const tabItems = [
    {
      key: 'review',
      label: (
        <span className="tab-label">
          <FileDoneOutlined /> 智能审核
          {ruleGroups.some((item) => item.status === 'fail') &&
            <Badge count={ruleGroups.filter((item) => item.status === 'fail').length} />}
        </span>
      ),
      children: reviewTab,
    },
    {
      key: 'parsing-evidence',
      label: <span className="tab-label"><EyeOutlined /> 识别与证据</span>,
      children: <div className="workbench-parsing-view">
        <div>
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="原件字段识别与审核结果"
          description="系统自动从已上传原件识别、消歧并填入字段，疑点和依据供查阅修改。原件缺失或无法确定的内容如实提示，不补造材料。"
          action={<Button size="small" loading={refreshingParsing} disabled={resolvingFieldsWithAi}
            onClick={() => void refreshSnapshot()}>刷新状态</Button>}
        />
        {fieldRecognitionFailed && <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="字段识别存在技术失败"
          description="已有结果与原文证据保留；可重新识别失败材料。"
          action={<Button size="small" type="primary" loading={resolvingFieldsWithAi}
            disabled={refreshingParsing || serverProcessing} onClick={() => void resolveFieldsWithAi(selectedMaterial?.id)}>重新识别字段</Button>}
        />}
        {!!persistedFieldErrors.length && <Collapse size="small" items={[{
          key: 'field-errors', label: '字段处理技术诊断',
          children: <ul>{persistedFieldErrors.map((error, index) => <li key={index}>{[
            error.id ?? error.doc_code ?? error.run_id ?? '未提供定位', error.code, error.exception_type,
          ].filter(Boolean).map(String).join(' · ')}</li>)}</ul>,
        }]} />}
        {resolvingFieldsWithAi && <Alert type="info" showIcon message="正在重新识别字段并同步审核状态，请稍候。" />}
        {fieldResolutionNotice && <FieldResolutionNotice summary={fieldResolutionNotice} />}
        {fieldResolutionError && <Alert type="error" showIcon closable onClose={() => setFieldResolutionError(null)} message={fieldResolutionError} />}
        {selectedDocumentId != null && <div className="selected-material-head">
          <Tag>当前材料：{selectedMaterial && typeLabel(selectedMaterial.type_code)}</Tag>
          <Button size="small" onClick={() => setSelectedDocumentId(null)}>显示全部材料</Button>
        </div>}
        <ParsingEvidencePanel key={`${code}:${selectedDocumentId ?? 'all'}`} documents={(detail?.documents ?? []).filter(
          (doc) => selectedDocumentId == null || doc.id === selectedDocumentId)} onLocate={pdf.locateRow}
        onBrowseDocument={pdf.browseDocument}
        onRelatedReview={(document, row) => selectField(document, row.key, row.label)}
        onSaveField={canEdit ? (document, row, value) => saveFieldAndConfirm(document, row, value) : undefined}
        onConfirmField={canEdit ? (document, row) => void confirmParsedField(document, row) : undefined} />
        </div>
      </div>,
    },
    {
      key: 'final',
      label: (
          <span className="tab-label">
          <MailOutlined /> 回复邮件
        </span>
      ),
      children: finalTab,
    },
  ]

  const citedFinding = reviewFindings.find(item => item.finding_id === focusedFindingId)
  const assistantContext = selectedMaterial ? {
    key: `document:${selectedMaterial.id}:${selectedField?.fieldKey ?? 'all'}`,
    label: selectedField ? `${selectedMaterial.doc_code} · ${selectedField.label}`
      : `${typeLabel(selectedMaterial.type_code)} · ${selectedMaterial.doc_code}`,
    text: selectedField ? `${selectedField.label}：${serializeFieldValue(selectedMaterial.fields[selectedField.fieldKey])}`
      : `当前选择材料：${selectedMaterial.doc_code}；类别：${typeLabel(selectedMaterial.type_code)}。请从当前任务获授权原件读取内容。`,
    docId: String(selectedMaterial.id),
    page: selectedField ? selectedMaterial.field_sources?.[selectedField.fieldKey]?.page ?? undefined : undefined,
  } : citedFinding ? {
    key: `finding:${citedFinding.finding_id}`,
    label: `${citedFinding.rule_id} · ${citedFinding.rule_name}`,
    text: [citedFinding.reason, citedFinding.why].filter(Boolean).join('\n'),
  } : {
    key: `task:${code}`,
    label: `${code} · 当前任务`,
    text: `任务：${code}；客户：${detail?.customer_name ?? '未提供'}；当前视图：${activeTab === 'review' ? '智能审核' : activeTab === 'final' ? '回复邮件' : '识别与证据'}。请以当前任务获授权材料和有效审核版本为准。`,
  }

  return (
    <div className="task-review-page">
      {loadError && <Alert type="error" showIcon message="任务详情暂不可用"
        description="暂时无法确认当前任务状态，请刷新后查看，勿重复提交。"
        action={<Button onClick={() => void load().catch(() => {})}>刷新任务详情</Button>} />}
      {resultsError && <Alert type="warning" showIcon message="原规则核对结果暂不可用，任务材料和业务审核仍可查看"
        action={<Button onClick={() => void refreshResults().catch(() => {})}>刷新核对结果</Button>} />}
      <div
        className="page-head"
        style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', marginBottom: 12 }}
      >
        <div>
          <div className="title-row">
            <Button type="text" icon={<ArrowLeftOutlined />} onClick={() => navigate('/dashboard')}>
              返回我的待办
            </Button>
            <h2>{code}</h2><span className="task-heading-label">智能审核</span>
            {detail?.customer_name && (
              <span className="hdr-customer">客户：{detail.customer_name}</span>
            )}
            {detail && !detail.customer_name && <Tag color="warning">待关联客户</Tag>}
            {detail && <Tag color={statusType(detail.status)}>{statusText(detail.status, role)}</Tag>}
            <Button className="task-heading-pending" onClick={() => setTaskDrawerOpen(true)}>
              任务事项{reviewVerified ? ` ${reviewPending}` : ''}
            </Button>
            <Dropdown menu={{ items: [
              { key: 'preview', label: '查看审核过程报告', disabled: !processReportAvailable },
              { key: 'process', label: '下载审核过程报告', disabled: !processReportAvailable },
              { key: 'final', label: '下载最终审核报告', disabled: detail?.status !== 'completed' },
              { key: 'excel', label: '支持性材料明细 Excel（待接通）', disabled: true },
            ], onClick: ({ key }) => {
              if (key === 'preview') void previewBusinessProcessReport()
              if (key === 'process') void downloadBusinessProcessReport()
              if (key === 'final') void downloadBusinessReport()
            } }}>
              <Button icon={<DownloadOutlined />}>导出</Button>
            </Dropdown>
            {canReview && <Button disabled={acting || !taskReady || !reviewSummary.available || detail?.status === 'completed' || reviewPending > 0}
              loading={acting} icon={<CheckOutlined />} onClick={() => Modal.confirm({
                title: '关闭并归档当前任务', content: '将按当前审核版本记录归档。此操作不执行实际放款。',
                okText: '确认归档', cancelText: '取消', onOk: doComplete,
              })}>关闭归档</Button>}
            {assistantCollapsed && <Button aria-label="恢复慧眼助手" icon={<RobotOutlined />} onClick={() => setAssistantCollapsed(false)}>慧眼助手</Button>}
          </div>
          {detail && (
            <div className="hdr-facts">
              {graph.headerFacts.contractNo && (
                <span className="hf">贷款合同号 <b>{graph.headerFacts.contractNo}</b></span>
              )}
              <span className="hf">客户号 <b>{detail.customer_no || '待关联'}</b></span>
              <span className="hf muted">单据 {detail.documents.length} 份</span>
            </div>
          )}
        </div>
      </div>

      {reviewReadError && <Alert style={{ marginBottom: 12 }} type="error" showIcon
        message="当前审核状态读取失败，暂时无法确认结论"
        action={<Button onClick={() => void loadReview()}>刷新当前审核</Button>} />}
      {!reviewReadError && reviewExecution && ['queued', 'running', 'failed', 'interrupted'].includes(reviewExecution.status) && <Alert
        style={{ marginBottom: 12 }} showIcon type={reviewExecution.retryable ? 'warning' : 'info'}
        message={reviewExecution.stage === 'parse' && reviewExecution.status === 'running'
          ? '解析执行：处理中'
          : reviewExecution.status === 'failed' && reviewExecution.stage === 'review' && reviewFailureCount > 0
          ? `服务端执行状态：${reviewFailureCount} 项 AI 执行失败，已有审核结果已保存`
          : `服务端执行状态：${{ queued: '排队中', running: '处理中', failed: '失败', interrupted: '已中断', completed: '已结束' }[reviewExecution.status]}`}
        description={`${{ parse: '材料解析', submit: '保存解析结果', review: '业务初审', refresh: '更新解析' }[reviewExecution.stage]} · ${reviewExecution.detail || '状态来自服务器队列；现有材料和历史结果仍保留。'}`} />}
      {!reviewVerified && !reviewReadError && <Alert style={{ marginBottom: 12 }} type="warning"
        message={processReportAvailable
          ? '当前材料尚无有效业务审核结论。可查看或下载含未决项的过程报告；最终审批仍须依据有效审核版本。'
          : reviewLoading ? '正在读取审核状态，报告可用性待确认。'
          : '审核过程报告尚未生成，请等待首轮审核结果。'} />}
      <Splitter className="workbench-columns" onResizeEnd={(sizes) => {
        if (!assistantCollapsed && sizes[2]) setAssistantWidth(sizes[2])
      }}>
        <Splitter.Panel defaultSize={220} min={170} max="30%" collapsible>
          {materialTree}
          <div className="workbench-association-entry">
            <Button block onClick={() => setAssociationOpen(true)}>材料关联</Button>
          </div>
        </Splitter.Panel>
        <Splitter.Panel min="35%">
      <section id="task-review-panel" className="task-reference-review workbench-center" aria-label="材料比对与复核">
        <Card loading={loading}>
          <div className="task-review-runbar">
            <span className="task-review-current-status">{reviewSummary.label}</span>
            <span>审核批次：{review?.run_id ?? '暂无'} · {reviewVerified ? '当前材料版本' : '待确认当前版本'} · <span title={ruleSnapshotHash || undefined}>{ruleSnapshotHash ? `规则快照：${ruleSnapshotHash.slice(0, 12)}` : '规则版本未记录'}</span></span>
            <div className="review-resolution-progress">
              <span>人工处置</span>
              <div className="review-resolution-track" role="progressbar" aria-label="人工处置进度"
                aria-valuemin={0} aria-valuemax={Math.max(actionableFindings.length, 1)} aria-valuenow={resolvedFindings}>
                <span style={{ width: `${resolutionProgress}%` }} />
              </div>
              <b>{reviewVerified ? `${resolvedFindings} / ${actionableFindings.length}` : '等待当前审核结果'}</b>
            </div>
            <Button size="small" loading={reviewLoading} onClick={() => void loadReview()}>刷新审核状态</Button>
          </div>
          <Tabs activeKey={activeTab} onChange={setActiveTab} items={tabItems}
            tabBarExtraContent={<Button type="link" onClick={() => setTaskDrawerOpen(true)}>
              待处理事项{reviewVerified ? ` ${reviewPending}` : ''}
            </Button>} />
        </Card>
      </section>
        </Splitter.Panel>
        <Splitter.Panel size={assistantCollapsed ? 0 : assistantWidth} min={assistantCollapsed ? 0 : 280}
          max="48%" resizable={!assistantCollapsed}>
          <div hidden={assistantCollapsed} className={`workbench-assistant-shell${assistantExpanded ? ' is-expanded' : ''}`}>
            <WorkbenchAssistant taskCode={code} context={assistantContext}
              onCollapse={() => { setAssistantCollapsed(true); setAssistantExpanded(false) }}
              onExpand={() => setAssistantExpanded(value => !value)} expanded={assistantExpanded} />
          </div>
        </Splitter.Panel>
      </Splitter>
      <Drawer title="当前材料关联" width={560} open={associationOpen} onClose={() => setAssociationOpen(false)}>
        <Alert type="info" showIcon message="当前展示已有材料关系"
          description="人工调整关联与审核前确认开关尚未接通。这里的展示不会保存修改或启动重审。" />
        <div className="workbench-association-list">{graph.nodes.filter(node => node.kind === 'payment').map(node =>
          <section key={node.key}><h4>{node.title}</h4>
            {node.matchedSupports?.length ? node.matchedSupports.map(item => <Button type="link" key={item.doc.id}
              onClick={() => pdf.viewDoc(item.doc.id)}>{item.title}</Button>) : <p className="muted">暂无已展示的关联材料</p>}
          </section>)}
          {!graph.nodes.some(node => node.kind === 'payment') && <Empty description="暂无支付材料关系" />}
        </div>
      </Drawer>
      <Drawer title="任务事项" width={480} open={taskDrawerOpen} onClose={() => setTaskDrawerOpen(false)}>
        <div className="task-pending-navigation">
          <Button onClick={() => { setTaskDrawerOpen(false); setActiveTab('parsing-evidence') }}>识别与证据</Button>
          <Button onClick={() => { setTaskDrawerOpen(false); setActiveTab('final') }}>报告与回复</Button>
        </div>
        {!reviewVerified ? <Alert type="info" showIcon message="尚无当前有效审核结论，请刷新审核状态后查看待处理事项。" /> : <>
          <p className="muted">审核批次 {review?.run_id} · 待处置 {reviewPending} 项</p>
          <div className="task-pending-list">
            {reviewFindings.filter(findingNeedsAction).map(finding => <div className="task-pending-item" key={finding.finding_id}>
              <Tag className={findingRisk(finding) ? `rule-risk-tag risk-${findingRisk(finding)}` : 'rule-risk-pending'}>
                {findingRisk(finding) ? riskLabels[findingRisk(finding)!] : '未评定'}
              </Tag>
              <span><b>{finding.rule_id} · {finding.rule_name}</b><small>{finding.reason ?? finding.why}</small></span>
              <Button type="link" size="small" onClick={() => showReview(finding)}>查看处理</Button>
            </div>)}
            {!reviewPending && <Empty description="当前无待处置事项" />}
          </div>
        </>}
      </Drawer>

      <PdfSourceViewer visible={pdf.pdfVisible} source={pdf.pdfSource} onClose={pdf.close}
        mode={pdf.pdfMode} documents={pdf.pdfDocuments} onSelectDocument={pdf.selectDocument}
        onDownload={() => { const doc = detail?.documents.find(item => item.doc_code === pdf.pdfSource?.doc_code); if (doc) void downloadDoc(doc) }}
        sidePanel={<ParsingEvidencePanel key={pdf.pdfSource?.doc_code ?? 'none'} documents={(detail?.documents ?? []).filter(item => item.doc_code === pdf.pdfSource?.doc_code)}
          onLocate={pdf.locateRow} onBrowseDocument={pdf.browseDocument}
          onSaveField={canEdit ? saveFieldAndConfirm : undefined}
          onConfirmField={canEdit ? (document, row) => void confirmParsedField(document, row) : undefined} />} />

      {processReportPreview}

      {/* 经办人字段更正弹窗 */}
      <Modal
        title={`更正字段：${editRow?.label ?? ''}`}
        open={!!editRow}
        onCancel={() => setEditRow(null)}
        onOk={() => void saveEdit()}
        confirmLoading={savingEdit}
        okText="保存并重新核对"
        cancelText="取消"
        width={760}
        destroyOnHidden
      >
        <p className="muted" style={{ marginBottom: 8 }}>
          修改抓取到的识别值。内容较长（多个借款人、多行地址、明细行）时可直接换行书写，输入框会随内容自动变高。保存后系统将自动重新核对并刷新判定结果。
        </p>
        <Input.TextArea
          value={editValue}
          onChange={(e) => setEditValue(e.target.value)}
          autoSize={{ minRows: 4, maxRows: 16 }}
          style={{ fontSize: 13, lineHeight: 1.7, wordBreak: 'break-word' }}
          placeholder="请输入正确的值"
          autoFocus
        />
      </Modal>
    </div>
  )
}
