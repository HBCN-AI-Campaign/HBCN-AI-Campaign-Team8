import { useEffect, useRef, useState } from 'react'
import axios from 'axios'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'
import {
  App as AntdApp,
  Alert,
  Button,
  Card,
  Collapse,
  Empty,
  Form,
  Input,
  Modal,
  Space,
  Spin,
  Splitter,
  Select,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from 'antd'
import {
  ArrowLeftOutlined,
  CheckOutlined,
  DownloadOutlined,
  EditOutlined,
  EyeOutlined,
  FileDoneOutlined,
  PaperClipOutlined,
  RollbackOutlined,
  SendOutlined,
  RobotOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { useAuthStore } from '@/stores/auth'
import { api, apiErrorMessage } from '@/api'
import { downloadSupportingMaterialsExcel } from '@/supportingExport'
import { http } from '@/api'
import { DIMENSION_NAME, statusText, statusType, typeLabel } from '@/utils'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import ExecutionProgress from '@/components/ExecutionProgress'
import type { BusinessReviewFinding, CheckResult, DocumentOut, ExecutionInfo, FieldSource, TaskAssociationOut, TaskAssociationUpdate } from '@/types'
import { useChecks, toRows, type RowData } from './task-object/hooks/useChecks'
import { useBusinessReview } from './task-object/hooks/useBusinessReview'
import { usePdfLocator } from './task-object/hooks/usePdfLocator'
import { useSupplement } from './task-object/hooks/useSupplement'
import { useObjectGraph } from './task-object/hooks/useObjectGraph'
import MaterialSidebar, { materialDisplayName } from './task-object/MaterialSidebar'
import { savedFieldLabel } from '@/parsing/FieldEvidenceEditor'
import TaskBusinessOverview from './task-object/TaskBusinessOverview'
import Team9ReportView from './task-object/Team9ReportView'
import WorkbenchAssistant from './task-object/WorkbenchAssistant'
import TaskMailPanel from './task-object/TaskMailPanel'
import SubmitReviewAction from './task-object/SubmitReviewAction'
import './task-object/TaskReviewWorkspace.css'
import SupplementDocuments from '@/business-review/SupplementDocuments'
import BusinessReviewPanel from './task-object/BusinessReviewPanel'
import { ReviewCollapse, ReviewDisclosure } from './task-object/ReviewDisclosure'
import CaseBusinessIntro from './task-object/CaseBusinessIntro'
import ParsingEvidencePanel, { getRows, type FieldRow } from './task-object/ParsingEvidencePanel'
import { summarizeFieldResolution, type FieldResolutionSummary } from './task-object/fieldResolution'
import FieldResolutionNotice from './task-object/FieldResolutionNotice'
import { findingNeedsAction, summarizeReview } from './task-object/reviewSnapshot'
import { countRisks, findingNotApplicable, findingRisk, findingsForRisk, findingsForScopeWithChecks, highestRisk, isParsingDiagnostic, riskLabels, type RiskFilter } from './task-object/reviewRisk'
import { reviewDisplayText } from './task-object/reviewEvidence'
import GlossaryText from './task-object/glossary/GlossaryText'
import { useGlossary } from './task-object/glossary/useGlossary'
import TaskReviewConfig from '@/review-config/TaskReviewConfig'
import GuaranteeSubjects from '@/review-config/GuaranteeSubjects'
import GuaranteeReviewSummary from '@/review-config/GuaranteeReviewSummary'
import { isGuaranteeSet, type ReviewConfig } from '@/review-config/types'
import { reviewConfigApi } from '@/review-config/api'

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
  const userId = useAuthStore((s) => s.userId)
  const { review, loading: reviewLoading, error: reviewReadError, load: loadReview, applyReview, progressError } = useBusinessReview(code, false)
  const reviewLoaded = review !== null
  const reviewVerified = reviewLoaded && review.is_current
  const reviewFindings = review?.findings ?? []
  const reviewPending = reviewFindings.filter(findingNeedsAction).length
  const [refreshingParsing, setRefreshingParsing] = useState(false)
  const [resolvingFieldsWithAi, setResolvingFieldsWithAi] = useState(false)
  const [fieldResolutionError, setFieldResolutionError] = useState<string | null>(null)
  const [fieldResolutionNotice, setFieldResolutionNotice] = useState<FieldResolutionSummary | null>(null)
  const reviewFieldErrors = review?.decision_model?.field_resolution?.errors ?? []
  const previousExecution = useRef<{ code: string; execution: ExecutionInfo | null } | null>(null)
  const [activeTab, setActiveTab] = useState(() =>
    requestedTab && ['parsing-evidence', 'review'].includes(requestedTab) ? requestedTab : 'review')
  useEffect(() => {
    setActiveTab(requestedTab && ['parsing-evidence', 'review'].includes(requestedTab) ? requestedTab : 'review')
  }, [code, requestedTab])
  const [selectedDocumentId, setSelectedDocumentId] = useState<number | null>(null)
  const [selectedField, setSelectedField] = useState<{ docId: number; fieldKey: string; label: string } | null>(null)
  const [riskFilter, setRiskFilter] = useState<RiskFilter>('all')
  const [focusRequest, setFocusRequest] = useState(0)
  const [focusedFindingId, setFocusedFindingId] = useState<string | null>(null)
  const [reviewNoteDrafts, setReviewNoteDrafts] = useState<{ code: string; notes: Record<string, string> }>({ code, notes: {} })
  const supplementalNotes = reviewNoteDrafts.code === code ? reviewNoteDrafts.notes : {}
  const changeSupplementalNote = (findingId: string, value: string) => {
    if (pageCode.current !== code) return
    setReviewNoteDrafts(previous => ({ code, notes: {
      ...(previous.code === code ? previous.notes : {}), [findingId]: value,
    } }))
  }
  useEffect(() => { setReviewNoteDrafts({ code, notes: {} }) }, [code])
  const [linkedFindingIds, setLinkedFindingIds] = useState<string[]>([])
  const [detailsModalOpen, setDetailsModalOpen] = useState(false)
  const [adoptionCapability, setAdoptionCapability] = useState<{ code: string; supported: boolean }>({ code: '', supported: false })
  useEffect(() => {
    let active = true
    setAdoptionCapability({ code, supported: false })
    if (code) void api.assistantAdoptionCapability(code).then(supported => {
      if (active) setAdoptionCapability({ code, supported })
    }).catch(() => { if (active) setAdoptionCapability({ code, supported: false }) })
    return () => { active = false }
  }, [code])
  const canAdoptWithAudit = adoptionCapability.code === code && adoptionCapability.supported
  const [adoption, setAdoption] = useState<{ sessionId: number; messageId: number; content: string; citations: { label?: string; source?: string; page?: number | null }[] } | null>(null)
  const [adoptionDoc, setAdoptionDoc] = useState<number | null>(null)
  const [adoptionField, setAdoptionField] = useState<string | null>(null)
  const [adoptionValue, setAdoptionValue] = useState('')
  const [adoptionSaving, setAdoptionSaving] = useState(false)
  const [adoptionTouched, setAdoptionTouched] = useState(false)
  const [adoptionExpected, setAdoptionExpected] = useState<{ present: boolean; value: unknown } | null>(null)
  const [reviewView, setReviewView] = useState<'team8' | 'team9'>('team8')
  const [reportSection, setReportSection] = useState<'report' | 'rules' | 'mail' | 'actions'>('report')
  const [supplementModalOpen, setSupplementModalOpen] = useState(false)
  const [replacementTarget, setReplacementTarget] = useState<DocumentOut | null>(null)
  const [supplementKey, setSupplementKey] = useState(0)
  const [rerunning, setRerunning] = useState(false)
  useEffect(() => { setRerunning(false) }, [code])
  const [attachmentsOpen, setAttachmentsOpen] = useState(false)
  const [assistantCollapsed, setAssistantCollapsed] = useState(true)
  const [assistantExpanded, setAssistantExpanded] = useState(false)
  const [exportingExcel, setExportingExcel] = useState(false)
  const [historyRuns, setHistoryRuns] = useState<{id:number;created_at:string;status:string;input_hash:string}[]>([])
  const [historyCompare, setHistoryCompare] = useState<Awaited<ReturnType<typeof api.compareReviewHistory>> | null>(null)
  useEffect(() => { setExportingExcel(false) }, [code])
  const [reviewDocumentTypes, setReviewDocumentTypes] = useState<ReviewConfig['document_types']>([])
  const [association, setAssociation] = useState<TaskAssociationOut | null>(null)
  const [associationLoading, setAssociationLoading] = useState(false)
  const [associationError, setAssociationError] = useState('')
  const [associationOpenRequest, setAssociationOpenRequest] = useState(0)
  const associationRequest = useRef(0)
  const associationRefresh = useRef(0)
  useEffect(() => {
    setAssociation(null); setAssociationError(''); setAssociationOpenRequest(0); associationRequest.current += 1
  }, [code])
  const [assistantWidth, setAssistantWidth] = useState<number | string>('26%')
  useEffect(() => {
    if (!assistantExpanded) return
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { if (window.matchMedia('(max-width: 760px)').matches) setAssistantCollapsed(true); setAssistantExpanded(false) }
    }
    window.addEventListener('keydown', closeOnEscape)
    return () => window.removeEventListener('keydown', closeOnEscape)
  }, [assistantExpanded])
  useEffect(() => {
    setSelectedDocumentId(null)
    setSupplementModalOpen(false); setReplacementTarget(null)
    setSelectedField(null)
    setRiskFilter('all')
    setFocusedFindingId(null)
  }, [code])
  const canReview = role === 'reviewer'
  const canEdit = role === 'operator'
  // 术语解释：命中索引用于规则说明文字的就地高亮；仅审核人员用到（卡片在右栏按 canReview 渲染）。
  const glossary = useGlossary()

  const checks = useChecks(code, message)
  const {
    detail,
    setDetail,
    captureDetailRefresh,
    results,
    loading,
    loadError,
    resultsError,
    acting,
    attachableDocs,
    downloadDoc,
    load,
    refreshResults,
    doComplete,
  } = checks
  const taskReady = detail?.task_code === code && !loadError
  useEffect(() => {
    let active = true
    setReviewDocumentTypes([])
    if (detail?.task_code === code) void reviewConfigApi.get(code).then(config => {
      if (active) setReviewDocumentTypes(config.document_types ?? [])
    }).catch(() => { /* Saved raw text remains visible if its label catalogue is unavailable. */ })
    return () => { active = false }
  }, [code, detail?.task_code, detail?.rule_set_id])
  useEffect(() => {
    let active = true
    setHistoryRuns([]); setHistoryCompare(null)
    if (taskReady) void api.reviewHistory(code).then(result => { if (active) setHistoryRuns(result.runs) }).catch(() => {})
    return () => { active = false }
  }, [code, taskReady])
  const canEditFields = canEdit && detail?.status !== 'completed'
  // Only the assigned checker of a guarantee awaiting review may correct values.
  const canCheckerCorrect = role === 'reviewer' && !!userId && detail?.assigned_reviewer_id === userId
    && detail?.status === 'to_recheck' && isGuaranteeSet(detail?.rule_set_id, detail?.review_kind)
  const canCorrectFields = canEditFields || canCheckerCorrect
  const setLoadingInert = (node: HTMLDivElement | null) => { node?.toggleAttribute('inert', loading) }
  const reviewExecution = review?.execution ?? (detail?.task_code === code ? detail.execution : null) ?? null
  const waitingForRecovery = reviewExecution?.recovery_pending === true
  const reviewFailureCount = review?.is_current
    ? review.findings.filter(finding => finding.c1_review?.service_error).length : 0
  const updatedRuleCount = new Set(review?.updated_rule_ids ?? []).size
  const incompleteExecutionLabel = taskReady && detail?.status !== 'completed'
    ? waitingForRecovery ? '等待后台恢复审核'
      : reviewExecution?.status === 'failed' ? '审核未完成'
      : reviewExecution?.status === 'interrupted' ? '审核已中断'
        : detail?.status === 'ai_reviewing' && reviewExecution?.status === 'completed'
          ? reviewFailureCount > 0 ? '审核已结束，部分检查未完成' : '审核已结束，待处理'
          : null
    : null
  const associationMaterialIdentity = JSON.stringify((detail?.documents ?? [])
    .map(document => [document.id, document.doc_code, document.type_code, document.pdf_file])
    .sort((left, right) => Number(left[0]) - Number(right[0])))
  useEffect(() => {
    if (!code) return
    const request = ++associationRequest.current
    setAssociationLoading(true); setAssociationError('')
    void http.get<TaskAssociationOut>(`/api/tasks/${encodeURIComponent(code)}/associations`).then(response => {
      if (request === associationRequest.current) setAssociation(response.data)
    }).catch(error => {
      if (request === associationRequest.current) setAssociationError(apiErrorMessage(error, '材料关联读取失败，请重试。'))
    }).finally(() => { if (request === associationRequest.current) setAssociationLoading(false) })
    return () => { associationRequest.current += 1 }
  }, [code, review?.run_id, detail?.association_status, reviewExecution?.status, associationMaterialIdentity])
  const serverProcessing = waitingForRecovery || ['queued', 'running'].includes(reviewExecution?.status ?? '')

  const pdf = usePdfLocator(detail, message)
  const selectedMaterial = detail?.documents?.find((doc) => doc.id === selectedDocumentId)
  const recognitionDocument = selectedMaterial ?? detail?.documents?.[0]
  const recognitionPdf = usePdfLocator(detail, message,
    JSON.stringify([recognitionDocument?.id, recognitionDocument?.pdf_file]))
  const viewedDocument = pdf.pdfSource?.pdf_file
    ? detail?.documents.find(document => document.doc_code === pdf.pdfSource?.doc_code
      && document.pdf_file === pdf.pdfSource?.pdf_file)
    : undefined
  const supp = useSupplement(code, (d, supplemented) => {
    setDetail(d)
    void refreshResults().catch(() => {})
    if (!supplemented) void loadReview(false, true)
  }, message, (accepted, hasMaterialChanges) => {
    setDetail(previous => previous?.task_code === code ? { ...previous, ...accepted } : previous)
    setSupplementModalOpen(false)
    setActiveTab(hasMaterialChanges ? 'parsing-evidence' : 'review')
    void loadReview(false, true)
  }, reviewLoaded && detail?.status !== 'to_recheck' && detail?.status !== 'completed'
    ? review.current_supplement_digest ?? review.current_input_digest ?? '' : '', () => {
    const applyDetail = captureDetailRefresh()
    return (fresh, supplemented) => {
      if (!applyDetail(fresh)) return
      void refreshResults().catch(() => {})
      if (!supplemented) void loadReview(false, true)
    }
  })

  // 对象链路图 + 支付指令↔支持性材料匹配 + 节点状态灯
  const graph = useObjectGraph(detail, results, association, review)

  // 四态设计：补件由初审人（owner）自主发起，任务完成前一直有效；
  // 仅「待复核(to_recheck)」与「已完成(completed)」不可补件。need_supplement 已废弃。
  // 必须等 detail 加载完成后再判定，否则 detail 为 null 时会误判为可补件并渲染出补件卡片导致崩溃。
  const canSupplement = !!detail && canEdit && detail.status !== 'to_recheck' && detail.status !== 'completed'
  const reviewSummary = summarizeReview(reviewFindings, reviewLoaded, reviewVerified)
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
        || ((previous.execution.recovery_pending === true || ['queued', 'running'].includes(previous.execution.status))
          && !(execution.recovery_pending === true || ['queued', 'running'].includes(execution.status))))) void load().catch(() => {})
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
      setDetail(updated) // 保存事实，显式重审另行进行
      setEditRow(null)
      message.success('字段已保存，原审核结果待更新；审核状态正在刷新。')
      const [rows, snapshot] = await Promise.all([refreshResults(), loadReview(false, true)])
      if (isCurrentPage(generation)) {
        if (!rows || !snapshot) message.warning('字段已保存，审核状态暂未刷新；请刷新查看，勿重复保存。')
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

  // 写回执决定保存是否完成；全案状态读取在后台更新，不作为人工核实前置。
  const refreshFieldViews = () => {
    const generation = pageGeneration.current
    void Promise.allSettled([refreshResults(), loadReview(false, true)]).then(([rows, snapshot]) => {
      if (!isCurrentPage(generation)) return
      if (rows.status === 'rejected' || rows.value == null || snapshot.status === 'rejected' || snapshot.value == null) {
        message.warning('字段操作已保存，部分状态暂未刷新；请刷新查看，勿重复提交。')
      }
    })
  }

  const recoverFieldViews = () => {
    const generation = pageGeneration.current
    const recoveryDetail = detail
    // load()会令外层Card切换loading并卸载字段草稿；恢复只读不能丢掉未确认的编辑。
    void api.taskDetail(code).then(fresh => {
      if (isCurrentPage(generation)) setDetail(previous => previous === recoveryDetail ? fresh : previous)
    }).catch(() => { /* 原错误提示保持，读取失败不重复写入。 */ })
    void loadReview(false, true)
  }

  /** 核对面板里就地改完值后提交：先保存新值，再以服务器当前值记录人工核实。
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
      message.success('新值已保存，正在记录人工核实；原审核结果待更新')
      const fresh = updated.documents.find((item) => item.id === document.id) ?? document
      await confirmParsedField(fresh, row, false)
    } catch {
      if (!isCurrentPage(generation)) return
      message.warning(accepted ? '新值已保存，人工核实未完成；请核对后再操作。'
        : '字段保存响应未确认，已尝试读取最新结果；未重复提交，请核对后再操作。')
      if (!accepted) {
        recoverFieldViews()
        throw new Error('FIELD_SAVE_UNCONFIRMED')
      }
    } finally {
      if (accepted && isCurrentPage(generation)) refreshFieldViews()
      if (inlineCommand.current === operation) inlineCommand.current = null
    }
  }

  const confirmParsedField = async (document: DocumentOut, row: FieldRow, refresh = true) => {
    const generation = pageGeneration.current
    if (!isCurrentPage(generation)) return
    const edited = Array.isArray(document.fields?._field_edits)
      && document.fields._field_edits.some((edit: { field_key?: string }) => edit.field_key === row.key)
    // 改值后decision可能仍回退旧machine来源；只有显式当前来源可作为新值定位。
    const source = document.field_sources?.[row.key] ?? (edited ? null : fieldSource(document, row.key, row.machine.source))
    const box = source?.bbox
    const located = Number.isInteger(source?.page) && (source?.page ?? 0) > 0
      && Array.isArray(box) && box.length === 4 && box.every(n => Number.isFinite(n) && n >= 0 && n <= 1)
      && box[2] > box[0] && box[3] > box[1]
    let accepted = false
    try {
      const decision = document.field_decisions?.[row.key]
      const valueKey = decision && (['working_value', 'effective_value', 'value'] as const)
        .find(key => Object.prototype.hasOwnProperty.call(decision, key))
      const current = valueKey ? decision![valueKey] : document.fields?.[row.key]
      if (current == null || current === '') {
        message.warning('当前尚无已保存的工作值，候选保持待核实。可在字段编辑中查改，不影响初审及含未决报告。')
        return
      }
      const updated = await api.verifyDocumentFields(code, document.id, [{
        field_key: row.key,
        status: 'confirmed',
        basis_note: located ? '已在原件证据中核对' : '人工核实当前工作值',
        source_ref: located ? `第${source?.page}页 ${box!.join(',')}` : '',
      }])
      if (!isCurrentPage(generation)) return
      accepted = true
      setDetail(updated)
      message.success('字段核实已记录，原审核结果待更新；可在审核页发起重审')
    } catch {
      if (!isCurrentPage(generation)) return
      if (refresh) {
        message.warning(accepted
          ? '字段核实已记录，部分状态暂未刷新；请刷新查看，勿重复确认。'
          : '字段核实响应未确认，已尝试读取最新结果；未重复提交。')
        if (!accepted) recoverFieldViews()
      }
      throw new Error('FIELD_CONFIRM_UNCONFIRMED')
    } finally {
      if (accepted && refresh && isCurrentPage(generation)) refreshFieldViews()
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
      if (response.execution) previousExecution.current = { code, execution: response.execution }
      const [rows, snapshot] = await Promise.all([refreshResults(), loadReview(false, true, response.execution)])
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
    { title: '项目', dataIndex: 'label', width: 180, render: (label: string) =>
      (detail?.documents ?? []).reduce((text, doc) => doc.doc_code
        ? text.split(doc.doc_code).join(materialDisplayName(doc, detail?.documents ?? [])) : text, label) },
    {
      title: '值',
      dataIndex: 'value',
      render: (v: string, row) => {
        const editable = canCorrectFields && !!(row.source?.doc_id && row.source?.field_key)
        return (
          <span className="rule-value-cell">
            <span className={row.flag === 'bad' ? 'badvalue' : undefined} style={{ whiteSpace: 'pre-wrap' }}>{reviewDisplayText(v)}</span>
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
      title: '看原文',
      width: 120,
      align: 'center',
      render: (_, row) =>
        row.source?.pdf_file ? (
          <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => pdf.locateRow(row.source)}>
            看原文
          </Button>
        ) : (
          <span className="muted">—</span>
        ),
    },
  ]

  // 各类核对集中展示；按材料筛选时保留缺少关联元数据的全案规则。
  useEffect(() => {
    if (!taskReady || !detail) return
    if (selectedDocumentId != null && !detail.documents.some(document => document.id === selectedDocumentId)) {
      setSelectedDocumentId(null)
    }
    if (selectedField && !detail.documents.some(document => document.id === selectedField.docId)) {
      setSelectedField(null)
    }
  }, [detail, taskReady, selectedDocumentId, selectedField])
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
    ? findingsInScope.filter(finding => !isParsingDiagnostic(finding))
    : []
  const businessChecks = fieldRelatedChecks.filter(check => !isParsingDiagnostic({ tier: '', rule_id: check.rule_id }))
  const riskCounts = countRisks(currentRiskFindings)
  const visibleRiskFindings = findingsForRisk(findingsInScope.filter(finding => !isParsingDiagnostic(finding)), riskFilter, reviewVerified)
  // Guarantee results are identified by finding_id (rule + subject), not the legacy rule rows.
  const riskFilteredChecks = isGuaranteeSet(detail?.rule_set_id, detail?.review_kind) ? [] : riskFilter === 'all' ? businessChecks
    : businessChecks.filter(check => {
      const findings = currentRiskFindings.filter(finding => finding.rule_id === check.rule_id)
      return riskFilter === 'unrated' ? !findings.length || findings.some(finding => !findingRisk(finding))
        : findingsForRisk(findings, riskFilter, reviewVerified).length > 0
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
  const renderRuleVerdict = (ruleIds: string[]) => {
    const findings = findingsForRule(ruleIds)
    const risk = highestRisk(findings)
    return risk ? <Tag className={`rule-risk-tag risk-${risk}`}>{riskLabels[risk]}</Tag>
      : findings.length > 0 && findings.every(findingNotApplicable) ? <Tag>不适用</Tag> : null
  }
  const selectMaterial = (document: DocumentOut | null) => {
    setSelectedDocumentId(document?.id ?? null)
    setSelectedField(null)
    setFocusedFindingId(null)
    setLinkedFindingIds([])
  }
  const showReview = (finding?: BusinessReviewFinding) => {
    if (finding && !findingsInScope.some(item => item.finding_id === finding.finding_id)) {
      setSelectedDocumentId(null)
      setSelectedField(null)
    }
    if (finding && !findingsForRisk([finding], riskFilter, reviewVerified).length) setRiskFilter('all')
    setActiveTab('review')
    setFocusedFindingId(finding?.finding_id ?? null)
    setFocusRequest(value => value + 1)
    setDetailsModalOpen(true)
    window.setTimeout(() => document.getElementById(finding
      ? `business-finding-${finding.finding_id}` : 'task-review-actions')?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }), 180)
  }
  const selectField = (document: DocumentOut, fieldKey: string, label: string) => {
    setSelectedDocumentId(document.id)
    setSelectedField({ docId: document.id, fieldKey, label })
    setFocusedFindingId(null)
    setRiskFilter('all')
    setActiveTab('review')
    setDetailsModalOpen(true)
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

  const renderSubRule = (r: CheckResult, index: number, count: number, groupName: string) => {
    const findings = findingsForRule([r.rule_id])
    const expanded = findings.some(finding => finding.finding_id === focusedFindingId
      || ['high', 'medium'].includes(findingRisk(finding) ?? ''))
    const revisions = [...new Map(reviewFindings.filter(finding => finding.rule_id === r.rule_id)
      .flatMap(finding => finding.rule_revision ? [[`${finding.rule_revision.rule_id}:${finding.rule_revision.version}`, finding.rule_revision] as const] : [])).values()]
    const content = <div className="sub-rule" key={r.rule_id}>
      {count === 1 && r.rule_name.trim() !== groupName.trim() &&
      <div className="sub-rule-head">
        <span className="rname">{r.rule_name}</span>
      </div>}
      <details className="review-rule-basis"><summary>适用规则</summary>
        {revisions.length ? revisions.map(revision => <div key={`${revision.rule_id}:${revision.version}`}>
          <strong>{revision.rule_id} · 版本 {revision.version}</strong>
          <p>{revision.description || '本轮未保存规则说明。'}</p>
          {revision.ai_prompt && <p>AI检查提示：{revision.ai_prompt}</p>}
        </div>) : <><strong>{r.rule_id}</strong><p>{review?.run_id ? '本轮未保存规则版本正文，不能以当前规则代替历史依据。' : r.rule_text || '本项未提供规则正文。'}</p></> }
      </details>
      {r.why && !(reviewVerified && relatedFindings.some(finding => finding.rule_id === r.rule_id)) && (
        <div className="why">
          <strong>判定说明：</strong>
          {/* 就地高亮说明文字里的专业术语（点击/悬浮查看释义）；仅审核人员启用。 */}
          {canReview ? <GlossaryText as="span" text={r.why} index={glossary} /> : r.why}
        </div>
      )}
      {r.suggestion && !(reviewVerified && relatedFindings.some(finding => finding.rule_id === r.rule_id)) && (
        <details className="review-finding-details">
          <summary>完整分析与提醒</summary>
          {canReview ? <GlossaryText as="span" text={r.suggestion} index={glossary} /> : r.suggestion}
        </details>
      )}
      {review && relatedFindings.some(finding => finding.rule_id === r.rule_id) && <BusinessReviewPanel
        inline
        supplementalNotes={supplementalNotes} onSupplementalNoteChange={changeSupplementalNote}
        glossary={glossary}
        code={code}
        review={{ ...review, findings: relatedFindings.filter(finding => finding.rule_id === r.rule_id) }}
        loading={reviewLoading}
        onRefresh={loadReview}
        documents={detail?.documents ?? []}
        canReview={(canEdit || canCheckerCorrect) && taskReady && detail?.status !== 'completed'} canResolveFindings={canEdit}
        onLocate={pdf.locateRow}
        onReviewChanged={applyReview}
        onProcessingFinished={async () => { await load() }}
      />}
      {r.detail?.length > 0 && !(review && relatedFindings.some(finding => finding.rule_id === r.rule_id)) && (
        <Table<RowData>
          columns={detailColumns}
          dataSource={toRows(r.detail)}
          size="small"
          bordered
          pagination={false}
          style={{ margin: '8px 0' }}
        />
      )}
    </div>
    return count > 1 ? <ReviewDisclosure className="sub-rule-disclosure" key={`${code}:${r.rule_id}`} initiallyOpen={expanded}
      focused={findings.some(finding => finding.finding_id === focusedFindingId)} focusRequest={focusRequest}>
      <summary className="sub-rule-head"><span className="sub-rule-number">（{index + 1}）</span>
        <span className="rname">{r.rule_name}</span>{renderRuleVerdict([r.rule_id])}</summary>
      {content}
    </ReviewDisclosure> : content
  }

  const renderRuleChecks = (groups: RuleNoGroup[], section: string) => groups.length ? (
    <ReviewCollapse className="task-numbered-rules" key={`${code}:${section}`}
      ready={reviewVerified} focusRequest={focusRequest}
      focusedKey={groups.find(group => group.items.some(item => relatedFindings.some(finding =>
        finding.rule_id === item.rule_id && finding.finding_id === focusedFindingId)))?.key}
      defaults={groups.filter(group => group.items.some(item => relatedFindings.some(finding =>
        finding.rule_id === item.rule_id && reviewVerified && ['high', 'medium'].includes(findingRisk(finding) ?? '')))).map(group => group.key)}
      items={groups.map((g) => ({
        key: g.key,
        label: (
          <span>
            {renderRuleVerdict(g.items.map(item => item.rule_id))}
            <span className="rname">{g.name}</span>
            <span className="rule-dimension">
              {DIMENSION_NAME[g.dimension]}
            </span>
            {g.items.length > 1 && <span className="muted" style={{ marginLeft: 8 }}>{g.items.length} 条明细</span>}
          </span>
        ),
        children: <div className="sub-rules">
          {g.items.map((item, index) => renderSubRule(item, index, g.items.length, g.name))}
        </div>,
      }))}
    />
  ) : <Empty description="暂无对应检查结果" />

  function refreshAssociationViews(includeReview: boolean) {
    const generation = pageGeneration.current
    const request = ++associationRefresh.current
    const previousDetail = detail
    const current = () => isCurrentPage(generation) && request === associationRefresh.current
    const reviewRead = includeReview ? loadReview(false, true) : Promise.resolve(true)
    const detailRead = api.taskDetail(code).then(fresh => {
      if (current()) setDetail(previous => previous === previousDetail ? fresh : previous)
      return true
    }).catch(() => false)
    // setDetail invalidates pending result reads, so refresh results afterwards.
    const resultsRead = includeReview ? detailRead.then(() => current() ? refreshResults() : null) : Promise.resolve(true)
    void Promise.allSettled([detailRead, resultsRead, reviewRead]).then(reads => {
      if (current() && reads.some(read => read.status === 'rejected' || read.value == null || read.value === false)) {
        message.warning('关联操作已保存，部分状态暂未刷新；请刷新查看，勿重复提交。')
      }
    })
  }

  async function changeAssociationMode(required: boolean) {
    const request = ++associationRequest.current
    try {
      const response = await http.put<TaskAssociationOut>(`/api/tasks/${encodeURIComponent(code)}/associations/mode`, { required })
      if (request !== associationRequest.current) return
      setAssociation(response.data); setAssociationError('')
      message.success('关联确认方式已保存；本次未启动审核。')
      refreshAssociationViews(false)
    } catch (error) {
      if (request === associationRequest.current) setAssociationError(apiErrorMessage(error, '关联确认方式保存失败，请重试。'))
    }
  }

  async function saveAssociation(payload: TaskAssociationUpdate) {
    const request = ++associationRequest.current
    try {
      const response = await http.put<TaskAssociationOut>(`/api/tasks/${encodeURIComponent(code)}/associations`, payload)
      if (request !== associationRequest.current) return
      setAssociation(response.data); setAssociationError('')
      message.success(payload.run_review ? '材料关联已确认，已提交审核。' : '材料关联已保存，原审核结果待更新。')
      refreshAssociationViews(true)
    } catch (error) {
      if (request === associationRequest.current) setAssociationError(apiErrorMessage(error, '关联保存未完成，请重试。'))
      throw error
    }
  }

  const openMaterials = (target: DocumentOut | null = null) => {
    setReplacementTarget(target); setSupplementKey(value => value + 1); setSupplementModalOpen(true)
  }
  const removeMaterial = (document: DocumentOut) => {
    const generation = pageGeneration.current
    Modal.confirm({ title: `删除${materialDisplayName(document, detail?.documents ?? [])}？`,
      content: '仅从本案当前材料中移除，历史原件和记录保留。原审核结果将标记待更新，不会自动启动审核。',
      okText: '删除材料', okButtonProps: { danger: true }, cancelText: '取消',
      async onOk() {
        if (!isCurrentPage(generation)) return
        let accepted = false
        try {
          const receipt = await api.removeTaskDocument(code, document.id)
          accepted = true
          if (!isCurrentPage(generation)) return
          setDetail(previous => previous ? { ...previous, ...receipt,
            documents: previous.documents.filter(item => item.id !== document.id) } : previous)
          if (selectedDocumentId === document.id) { setSelectedDocumentId(null); setSelectedField(null) }
          message.success('材料已移出本案，原审核结果待更新')
          await Promise.all([load(), loadReview(false, true)])
          const response = await http.get<TaskAssociationOut>(`/api/tasks/${encodeURIComponent(code)}/associations`)
          if (isCurrentPage(generation)) setAssociation(response.data)
        } catch (error) {
          if (isCurrentPage(generation)) {
            if (accepted) message.warning('材料已移除，页面刷新未完成，请刷新后查看最新状态。')
            else message.error(apiErrorMessage(error, '材料删除未确认，请刷新后核对。'))
          }
          if (!accepted) throw error
        }
      },
    })
  }
  const rerunReview = async (mode: 'affected' | 'all') => {
    if (rerunning || serverProcessing) return
    const generation = pageGeneration.current
    setRerunning(true)
    try {
      const result = await api.runBusinessReview(code, undefined, undefined, { review_mode: mode })
      if (!isCurrentPage(generation)) return
      applyReview(result); message.success('已提交审核，请查看执行进度')
      await load().catch(() => {
        if (isCurrentPage(generation)) message.warning('审核已提交，任务详情暂未刷新；请以执行进度为准，勿重复提交。')
      })
    } catch {
      if (!isCurrentPage(generation)) return
      // A lost response cannot tell us whether the server accepted the POST.
      // Recover by reading once; never submit another review automatically.
      const snapshot = await loadReview(false, true)
      if (!isCurrentPage(generation)) return
      message.warning(snapshot
        ? '审核请求未正常返回，已读取服务端状态；请以执行进度为准，勿重复提交。'
        : '审核响应未确认，请稍后刷新查看，勿重复提交。')
    }
    finally { if (isCurrentPage(generation)) setRerunning(false) }
  }

  const materialTree = (
        <aside className="task-reference-materials" aria-label="客户与材料">
          <Card title="客户与材料" size="small" loading={loading && !detail}>
            <h3>{detail?.customer_name_zh || detail?.customer_name || detail?.borrower || '客户待核实'}</h3>
            {detail?.customer_name_en && <p className="muted">{detail.customer_name_en}</p>}
            <p className="muted">客户号：{detail?.customer_no || '未提供'}</p>
            {isGuaranteeSet(detail?.rule_set_id, detail?.review_kind) ? <>
              <GuaranteeSubjects selectedId={selectedDocumentId} onSelectAll={() => { selectMaterial(null); setRiskFilter('all') }} code={code} documents={detail?.documents ?? []} canEdit={canEditFields && !serverProcessing}
                canManageMaterials={canSupplement && taskReady && !serverProcessing}
                onAddMaterial={() => openMaterials()} onReplaceMaterial={document => openMaterials(document)} onRemoveMaterial={removeMaterial}
                onSelect={id => selectMaterial(detail?.documents.find(doc => doc.id === id) ?? null)} onOpenOriginal={pdf.viewDoc} onUpdated={() => { void load() }} />
            </> : <MaterialSidebar key={code} documents={detail?.documents ?? []} nodes={graph.nodes} supports={graph.supports}
              canManageMaterials={canSupplement && taskReady && !serverProcessing}
              onAddMaterial={() => openMaterials()} onReplaceMaterial={document => openMaterials(document)} onRemoveMaterial={removeMaterial}
              association={association} associationError={associationError} associationOpenRequest={associationOpenRequest}
              reviewScope={reviewLoaded && !reviewReadError && review.task_code === code ? review : null}
              canEditAssociation={canEdit && taskReady && detail?.status !== 'completed'}
              associationLoading={associationLoading || serverProcessing}
              onSaveAssociation={saveAssociation} onAssociationModeChange={changeAssociationMode}
              selectedId={selectedDocumentId} onSelect={selectMaterial}
              onOpenOriginal={(document: DocumentOut) => pdf.viewDoc(document.id)}
              findings={reviewVerified ? reviewFindings : []} current={reviewVerified}
              checks={currentChecks}
              onSelectAll={() => { selectMaterial(null); setRiskFilter('all') }} />}
          </Card>
        </aside>
  )

  const rulesTab = (
    <>
      {!isGuaranteeSet(detail?.rule_set_id, detail?.review_kind) && <CaseBusinessIntro detail={detail} />}
      <BusinessReviewPanel glossary={glossary} compact hideExecution statusHandledByParent findingIds={[]} code={code} review={review} loading={reviewLoading}
        supplementalNotes={supplementalNotes} onSupplementalNoteChange={changeSupplementalNote}
        onRefresh={loadReview} canReview={(canEdit || canCheckerCorrect) && taskReady && detail?.status !== 'completed'} canResolveFindings={canEdit}
        onReviewChanged={applyReview} onProcessingFinished={async () => { await load() }}
        retrySlotId="review-retry-slot" />
      {isGuaranteeSet(detail?.rule_set_id, detail?.review_kind) ? <GuaranteeReviewSummary review={review} documentTypes={reviewDocumentTypes}
        selectedId={selectedDocumentId} documents={detail?.documents ?? []} onFinding={showReview}
        onFindings={ids => {
          setLinkedFindingIds(ids)
          if (ids.length) showReview(reviewFindings.find(item => item.finding_id === ids[0]))
          else setDetailsModalOpen(true)
        }} onDetails={() => setDetailsModalOpen(true)} /> : <TaskBusinessOverview detail={detail} selectedDocumentId={selectedDocumentId} selectedField={selectedField}
        review={review} checks={currentChecks} loading={loading}
        onSelectField={selectField} onSelectDocument={selectMaterial} onViewDocument={pdf.viewDoc}
        onLocateEvidence={pdf.locateRow} onSelectFinding={findingId => showReview(reviewFindings.find(item => item.finding_id === findingId))}
        onSelectFindings={ids => {
          setLinkedFindingIds(ids)
          if (ids.length) showReview(reviewFindings.find(item => item.finding_id === ids[0]))
          else setDetailsModalOpen(true)
        }}
        paymentMaterialIds={new Map(graph.nodes.filter(node => node.kind === 'payment' && node.doc)
          .map(node => [node.doc!.id, (node.matchedSupports ?? []).map(support => support.doc.id)]))}
        onRefresh={() => { void loadReview() }} refreshing={reviewLoading}
        retrySlotId="review-retry-slot"
      />}
    </>
  )

  const detailsContent = (
      <section className="workbench-unified-details" id="task-review-actions" aria-label="审核明细">
      <header className="workbench-section-heading"><h3>审核明细</h3><span>展开查看比对、依据与处置</span></header>
      {(selectedMaterial || selectedField) && <div className="selected-material-head">
        <Tag color="blue" className="selected-material-tag">{selectedField
          ? `关联字段：${selectedField.label}`
          : `正在审核：${materialDisplayName(selectedMaterial!, detail?.documents ?? [])}`}</Tag>
        {selectedField && <Button size="small" onClick={() => setSelectedField(null)}>返回当前材料核对</Button>}
        {selectedMaterial && <Button size="small" onClick={() => { setSelectedDocumentId(null); setSelectedField(null) }}>显示全案核对</Button>}
      </div>}
      {linkedFindingIds.length > 1 && <details className="review-finding-details review-linked-findings">
        <summary>相关审核明细 · {linkedFindingIds.length} 项</summary><Space wrap>{linkedFindingIds.map((id, index) => {
          const finding = reviewFindings.find(item => item.finding_id === id)
          return finding && <Button key={id} size="small" type={focusedFindingId === id ? 'primary' : 'default'}
            onClick={() => showReview(finding)}>{index + 1}. {finding.rule_name}</Button>
        })}
      </Space></details>}
      <div className="risk-filter-bar review-risk-tools" role="group" aria-label="按风险筛选规则">
        {([{ key: 'all', label: '全部' }, { key: 'high', label: '高风险' }, { key: 'medium', label: '中风险' },
          { key: 'low', label: '低风险' }, { key: 'not_applicable', label: '不适用' }] as const).map(option => (
          <Button key={option.key} size="small" type={riskFilter === option.key ? 'primary' : 'default'}
            disabled={option.key !== 'all' && !reviewVerified}
            aria-pressed={riskFilter === option.key}
            onClick={() => setRiskFilter(option.key)}>
            {option.label}{option.key === 'all' ? ` ${currentRiskFindings.length}`
              : ` ${reviewVerified ? riskCounts[option.key] ?? 0 : '—'}`}
          </Button>
        ))}
        {isGuaranteeSet(detail?.rule_set_id, detail?.review_kind) ? <span className="review-rule-count">显示 {relatedFindings.length} 项主体审核</span> : <span className="review-rule-count">显示 {countedGroups.length} 组 · {countedGroups.reduce((count, group) => count + group.items.length, 0)} 条
          {ruleGroups.length > numberedGroups.length && ` · ${ruleGroups.length - numberedGroups.length} 项提示`}
        </span>}
      </div>
      {!comparisonGroups.size && !orphanGroups.length && !relatedFindings.length && <Empty description="暂无交叉核对结果" />}
      {[...comparisonGroups]
        .sort(([, left], [, right]) => (left[0]?.no ?? 999) - (right[0]?.no ?? 999))
        .map(([label, groups]) => (
          <section key={label} className="comparison-group">
            <h3>{label} <Tag>{groups.length} 项</Tag></h3>
            {renderRuleChecks(groups, label)}
          </section>
        ))}
      {orphanGroups.length > 0 && <section className="comparison-group">
        <h3>其他核对 <Tag>{orphanGroups.length} 项</Tag></h3>
        {renderRuleChecks(orphanGroups, 'other')}
      </section>}
      <BusinessReviewPanel
        compact
        supplementalNotes={supplementalNotes} onSupplementalNoteChange={changeSupplementalNote}
        glossary={glossary}
        hideExecution
        code={code}
        review={visibleReview}
        findingIds={relatedFindings.filter(finding => !riskFilteredChecks.some(check => check.rule_id === finding.rule_id))
          .map(finding => finding.finding_id)}
        loading={reviewLoading}
        onRefresh={loadReview}
        documents={detail?.documents ?? []}
        canReview={(canEdit || canCheckerCorrect) && taskReady && detail?.status !== 'completed'} canResolveFindings={canEdit}
        onProcessingFinished={async () => { await load() }}
        onLocate={pdf.locateRow}
        onReviewChanged={applyReview}
        focusFindingId={focusedFindingId}
        focusRequest={focusRequest}
      />
      </section>
  )

  // ======= Tab 3：最终结果 =======
  const attachColumns: ColumnsType<DocumentOut> = [
    { title: '材料', render: (_, row) => materialDisplayName(row, detail?.documents ?? []), width: 220 },
    {
      title: '操作',
      width: 170,
      align: 'center',
      render: (_, row) =>
        row.pdf_file ? (
          <Space size={4}>
            <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => pdf.viewDoc(row.id)}>
              看原文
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

  const supplementForm = (
    <>
      <Alert
        type="warning"
        showIcon
        style={{ marginBottom: 14 }}
        message="保存新增或替换材料后，原审核结果待更新。请在审核页选择重审；仅补说明保留已有结果。"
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
        <SupplementDocuments key={supplementKey} code={code} existing={detail?.documents ?? []} replacementTarget={replacementTarget}
          disabled={supp.supping} autoParse
          onChange={supp.setSuppDocuments} onBusy={supp.setParsing} onSource={pdf.locateRow} />
      </Card>

      <Collapse style={{ marginBottom: 12 }} items={[{
        key: 'existing-fields', label: '可选：更正已有材料字段',
        children: (detail?.documents ?? []).map(d => <div key={d.id}>
          <Tag>{materialDisplayName(d, detail?.documents ?? [])}</Tag>
          {Object.entries(d.fields).filter(([key, value]) => !key.startsWith('_')
            && (value == null || typeof value !== 'object')).map(([key, value]) =>
            <Form.Item key={key} label={savedFieldLabel(d, key) || '其他识别值'}>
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
        保存材料与说明
      </Button>
    </>
  )

  const mailHeaderActions = (
    <Space size={8}>
      {canEdit && detail?.status !== 'completed' && !canSupplement && <Button size="small"
        icon={<PaperClipOutlined />} disabled={serverProcessing || acting || !taskReady}
        onClick={async () => {
          try { const task = await api.returnTask(code, ''); setDetail(previous => previous ? { ...previous, ...task } : previous); await loadReview(false, true) }
          catch (error) { message.error(apiErrorMessage(error, '补件入口暂不可用，请重试。')) }
        }}>去补件</Button>}
      {canSupplement && <Button size="small" type="primary" icon={<PaperClipOutlined />}
        onClick={() => openMaterials()}>去补件</Button>}
      <span id="mail-refresh-slot" className="mail-refresh-slot" />
    </Space>
  )

  const finalTab = (
    <>
      <TaskMailPanel key={code} code={code} review={review} headless refreshSlotId="mail-refresh-slot"
        attachments={attachableDocs.map(doc => ({ id: String(doc.id), name: doc.pdf_file?.split(/[\\/]/).pop() || materialDisplayName(doc, detail?.documents ?? []) }))}
        onReviewRecorded={() => { void load().catch(() => {}) }} />
      <div style={{ marginTop: 10 }}>
        <Button type="text" size="small" icon={<PaperClipOutlined />} onClick={() => setAttachmentsOpen(value => !value)}>
          附件原文（{attachableDocs.length} 份）
        </Button>
      </div>
      {attachmentsOpen && <div style={{ marginTop: 8 }}>
        <Table rowKey="id" columns={attachColumns} dataSource={detail?.documents ?? []}
          size="small" bordered pagination={false} />
        <p className="attach-tip">下载原件后按需要手动添加到邮件，系统不自动发送。</p>
      </div>}

    </>
  )

  const reviewTab = (
    <section className="review-rules-column" aria-label="规则核对">
      <div className="review-view-switch" role="group" aria-label="审核展示方式">
        <Button type={reviewView === 'team8' ? 'primary' : 'default'} aria-pressed={reviewView === 'team8'} onClick={() => setReviewView('team8')}>Team8审核</Button>
        <Button type={reviewView === 'team9' ? 'primary' : 'default'} aria-pressed={reviewView === 'team9'} onClick={() => setReviewView('team9')}>Team9报告</Button>
        {detail && <Button icon={<DownloadOutlined />}
          loading={exportingExcel} disabled={!taskReady} onClick={() => {
            const generation = pageGeneration.current
            setExportingExcel(true)
            void downloadSupportingMaterialsExcel(code)
              .catch(error => { if (isCurrentPage(generation)) return message.error(apiErrorMessage(error, '材料明细导出失败，请重试。')) })
              .finally(() => { if (isCurrentPage(generation)) setExportingExcel(false) })
          }}>导出贷款明细 Excel</Button>}
        {detail && isGuaranteeSet(detail.rule_set_id, detail.review_kind) && <Button icon={<DownloadOutlined />} loading={exportingExcel} disabled={!taskReady} onClick={() => { setExportingExcel(true); void api.downloadGuaranteeReviewExcel(code).catch(error => message.error(apiErrorMessage(error, '担保清单导出失败，请重试。'))).finally(() => setExportingExcel(false)) }}>导出担保审核清单</Button>}
      </div>
      <div hidden={reviewView !== 'team8'}>{rulesTab}</div>
      <div hidden={reviewView !== 'team9'}><Team9ReportView review={review} documents={detail?.documents ?? []}
        code={code} canWriteOperations={role === 'operator' && detail?.submitted_by === userId}
        documentTypes={reviewDocumentTypes ?? []} guarantee={isGuaranteeSet(detail?.rule_set_id, detail?.review_kind)} historyRuns={historyRuns} historyCompare={historyCompare} onCompareHistory={(before,after)=>{ setHistoryCompare(null); void api.compareReviewHistory(code,before,after).then(setHistoryCompare).catch(error=>message.error(apiErrorMessage(error,'审核轮次比较读取失败。'))) }}
        section={reportSection} onSectionChange={setReportSection}
        statusLabel={detail ? statusText(detail.status, role) : '暂不可用'} onLocate={pdf.locateRow}
        onReturnToFields={() => setActiveTab('parsing-evidence')}
        onFinding={ids => { setLinkedFindingIds(ids); const finding = reviewFindings.find(item => item.finding_id === ids[0]); if (finding) showReview(finding) }} /></div>
      <Modal title="审核明细" open={detailsModalOpen} onCancel={() => setDetailsModalOpen(false)}
        footer={null} width="min(1100px, 92vw)" styles={{ body: { maxHeight: '72vh', overflow: 'auto' } }}
        destroyOnHidden={false}>
        <div ref={setLoadingInert} aria-busy={loading}>{detailsContent}</div>
      </Modal>
      <section hidden={reviewView === 'team9' && reportSection !== 'mail'} className="review-mail-footer" aria-label="回复邮件" style={{ marginTop: 20, paddingTop: 16, borderTop: '1px solid #f0f0f0' }}>
        <header className="workbench-section-heading review-mail-heading">
          <h3>回复邮件</h3>
          {mailHeaderActions}
        </header>
        {finalTab}
      </section>
    </section>
  )

  const tabItems = [
    {
      key: 'review',
      label: (
        <span className="tab-label">
          <FileDoneOutlined /> 智能审核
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
          action={<Button size="small" loading={refreshingParsing} disabled={resolvingFieldsWithAi}
            onClick={() => void refreshSnapshot()}>刷新状态</Button>}
        />
        {fieldRecognitionFailed && <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="字段识别存在技术失败"
          description={canEditFields ? '已有结果与原文证据保留；可重新识别失败材料。'
            : '已有结果与原文证据保留，可查看诊断与原件。'}
          action={canEditFields && <Button size="small" type="primary" loading={resolvingFieldsWithAi}
            disabled={refreshingParsing || serverProcessing} onClick={() => void resolveFieldsWithAi(selectedMaterial?.id)}>重新识别并继续审核</Button>}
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
        {(() => {
          const documents = detail?.documents ?? []
          const document = selectedMaterial ?? documents[0]
          if (!document) return <Empty description="暂无材料" />
          const source = recognitionPdf.pdfSource?.doc_code === document.doc_code && recognitionPdf.pdfSource?.pdf_file === document.pdf_file
            ? recognitionPdf.pdfSource : { doc_code: document.doc_code, type_code: document.type_code, pdf_file: document.pdf_file ?? null, page: 1, bbox: [] }
          return <PdfSourceViewer key={`${code}:${document.id}`} embedded visible source={source} onClose={() => {}}
            documents={documents.map(doc => ({ doc_code: doc.doc_code, pdf_file: doc.pdf_file ?? null, label: `${materialDisplayName(doc, documents)} · ${doc.doc_code}` }))}
            onSelectDocument={index => selectMaterial(documents[index])}
            sidePanel={<ParsingEvidencePanel key={`${code}:${document.id}`} documents={[document]} locateOnSelect
              onLocate={recognitionPdf.locateRow} onBrowseDocument={recognitionPdf.browseDocument}
              onRelatedReview={(doc, row) => selectField(doc, row.key, row.label)}
              onSaveField={canCorrectFields ? (doc, row, value) => saveFieldAndConfirm(doc, row, value) : undefined}
              onConfirmField={canCorrectFields ? (doc, row) => confirmParsedField(doc, row) : undefined} />} />
        })()}
        </div>
      </div>,
    },
  ]

  const citedFinding = reviewFindings.find(item => item.finding_id === focusedFindingId)
  const assistantContext = citedFinding ? {
    key: `finding:${citedFinding.finding_id}`,
    label: citedFinding.rule_name,
    text: [citedFinding.reason, citedFinding.why].filter(Boolean).join('\n'),
  } : selectedMaterial ? {
    key: `document:${selectedMaterial.id}:${selectedField?.fieldKey ?? 'all'}`,
    label: selectedField ? `${materialDisplayName(selectedMaterial, detail?.documents ?? [])} · ${selectedField.label}`
      : materialDisplayName(selectedMaterial, detail?.documents ?? []),
    text: selectedField ? `${selectedField.label}：${serializeFieldValue(selectedMaterial.fields[selectedField.fieldKey])}`
      : `当前选择材料：${selectedMaterial.doc_code}；类别：${typeLabel(selectedMaterial.type_code)}。请从当前任务获授权原件读取内容。`,
    docId: String(selectedMaterial.id),
    page: selectedField ? selectedMaterial.field_sources?.[selectedField.fieldKey]?.page ?? undefined : undefined,
  } : {
    key: `task:${code}`,
    label: `${code} · 当前任务`,
    text: `任务：${code}；客户：${detail?.customer_name ?? '未提供'}；当前视图：${activeTab === 'review' ? '智能审核' : '识别与证据'}。请以当前任务获授权材料和有效审核版本为准。`,
  }

  return (
    <div className="task-review-page">
      <Splitter className="workbench-frame" onResize={(sizes) => {
        if (!assistantCollapsed && sizes[1]) setAssistantWidth(sizes[1])
      }}>
        <Splitter.Panel min="52%">
        <div className="workbench-main">
        <div className="workbench-case-header">
      {loadError && <Alert type="error" showIcon message="任务详情暂不可用"
        action={<Button onClick={() => void load().catch(() => {})}>刷新任务详情</Button>} />}
      {resultsError && <Alert type="warning" showIcon message="规则比对读取失败"
        action={<Button onClick={() => void refreshResults().catch(() => {})}>刷新核对结果</Button>} />}
      <div className="page-head">
        <div>
          <div className="title-row">
            <Button type="text" icon={<ArrowLeftOutlined />} onClick={() => navigate('/dashboard')}>
              返回我的待办
            </Button>
            <h2>{code}</h2>
            {detail && (detail.customer_name_zh || detail.customer_name || detail.customer_no) && (
              <span className="hdr-customer workbench-customer-identity">
                <span>{detail.customer_name_zh || detail.customer_name}</span>
                {detail.customer_name_zh && detail.customer_name_en && <span className="muted">{detail.customer_name_en}</span>}
              </span>
            )}
            {detail && !detail.customer_name && !detail.customer_name_zh && !detail.customer_no && <Tag color="warning">客户信息未提供</Tag>}
            {detail && <Tag color={incompleteExecutionLabel ? 'warning' : statusType(detail.status)}>
              {incompleteExecutionLabel || statusText(detail.status, role)}</Tag>}

          {detail && (
            <span className="hdr-facts">
              {graph.headerFacts.contractNo && (
                <span className="hf">贷款合同号 <b>{graph.headerFacts.contractNo}</b></span>
              )}
              <span className="hf muted">单据 {detail.documents.length} 份</span>
            </span>
          )}
          </div>
        </div>
      </div>
      <div className="workbench-case-toolbar">
        <Space wrap className="workbench-case-actions">
            {taskReady && <TaskReviewConfig key={code} code={code} canEdit={canEditFields && !serverProcessing}
              onChanged={value => { if (detail) setDetail({ ...detail, ...value }) }} />}
            {(canEdit || canCheckerCorrect) && taskReady && detail?.status !== 'completed' && <>
              <Button type="primary" loading={rerunning} disabled={reviewLoading || serverProcessing || associationLoading || (!!association?.required && !association.confirmed)}
                onClick={() => void rerunReview('affected')}>{review?.run_id ? '重审受影响项' : '开始审核'}</Button>
              <Button loading={rerunning} disabled={reviewLoading || serverProcessing || associationLoading || (!!association?.required && !association.confirmed)}
                onClick={() => void rerunReview('all')}>全部重新审核</Button>
            </>}
        </Space>
        {taskReady && updatedRuleCount > 0 && <Typography.Text type="secondary" className="workbench-rule-notice">
          有{updatedRuleCount}项规则已更新，重审后应用；历史结论保持原版本。
        </Typography.Text>}
        <Space wrap className="workbench-case-actions" style={{ marginInlineStart: 'auto', justifyContent: 'flex-end' }}>
            {canCheckerCorrect && taskReady && <Button disabled={acting || serverProcessing} onClick={() => {
              const generation = pageGeneration.current
              let comment = ''
              Modal.confirm({
                title: '退回经办人', content: <Input.TextArea placeholder="填写退回说明（选填）" onChange={event => { comment = event.target.value }} />,
                okText: '确认退回', cancelText: '取消', async onOk() {
                  if (!isCurrentPage(generation)) return
                  try {
                    const task = await api.returnTask(code, comment.trim())
                    if (isCurrentPage(generation)) setDetail(previous => previous ? { ...previous, ...task } : previous)
                  } catch (error) {
                    message.error(apiErrorMessage(error, '退回失败，请重试。'))
                    throw error
                  }
                },
              })
            }}>退回经办人</Button>}
            {canEdit && taskReady && detail?.status !== 'completed' && detail?.status !== 'to_recheck' &&
              <SubmitReviewAction key={code} code={code} disabled={serverProcessing || acting}
                onSubmitted={task => setDetail(previous => previous?.task_code === task.task_code
                  ? { ...previous, ...task } : previous)} />}
            {canReview && <Tooltip title={detail?.status !== 'to_recheck' && detail?.status !== 'completed'
              ? '请先由经办人提交终审，再复核邮件并归档。' : undefined}>
              <Button disabled={acting || reviewLoading || !taskReady || !reviewSummary.available || detail?.status !== 'to_recheck' || reviewPending > 0}
              loading={acting} icon={<CheckOutlined />} onClick={() => {
                const generation = pageGeneration.current
                Modal.confirm({
                  title: '关闭并归档当前任务', content: '将按当前审核版本记录归档。此操作不执行实际放款。',
                  okText: '确认归档', cancelText: '取消', async onOk() {
                    if (!isCurrentPage(generation)) return
                    await doComplete()
                  },
                })
              }}>关闭归档</Button></Tooltip>}
            {assistantCollapsed && <Button aria-label="恢复慧眼助手" icon={<RobotOutlined />} onClick={() => { setAssistantCollapsed(false); if (window.matchMedia('(max-width: 760px)').matches) setAssistantExpanded(true) }}>慧眼助手</Button>}
        </Space>
      </div>

      {reviewReadError && <Alert style={{ marginBottom: 12 }} type="error" showIcon
        message="当前审核状态读取失败，暂时无法确认结论"
        action={<Button onClick={() => void loadReview()}>刷新当前审核</Button>} />}
      {association?.required && !association.confirmed && association.status === 'awaiting_confirmation' && <Alert
        style={{ marginBottom: 12 }} type="warning" showIcon
        message="材料识别已完成，等待确认材料关联后继续审核"
        description="请核对每笔支付对应的合同、发票等材料。确认前任务会保留在这里，不会自动开始审核。"
        action={<Button type="primary" disabled={associationLoading}
          onClick={() => setAssociationOpenRequest(value => value + 1)}>查看并确认关联</Button>} />}
      {!reviewReadError && reviewExecution && serverProcessing &&
        <ExecutionProgress compact execution={reviewExecution} readError={progressError} materialLabel={name => {
          const documents = detail?.documents ?? []
          const doc = documents.find(item => item.doc_code === name || item.pdf_file?.split(/[\\/]/).pop() === name)
          return doc ? materialDisplayName(doc, documents) : name
        }} />}
      {!reviewReadError && reviewExecution && !serverProcessing && ['failed', 'interrupted'].includes(reviewExecution.status) && <Alert
        style={{ marginBottom: 12 }} showIcon type={reviewExecution.retryable ? 'warning' : 'info'}
        message={reviewExecution.status === 'failed' && reviewExecution.stage === 'review' && reviewFailureCount > 0
          ? `服务端执行状态：${reviewFailureCount} 项 AI 执行失败，已有审核结果已保存`
          : `服务端执行状态：${{ queued: '排队中', running: '处理中', failed: '失败', interrupted: '已中断', completed: '已结束' }[reviewExecution.status]}`}
        description={<>
          <span>已保存材料和已有结果保留，请查看下方已完成结果与未完成项。</span>
          {reviewExecution.detail && <details><summary>查看执行说明</summary>{reviewExecution.detail}</details>}
        </>} />}
      {!reviewVerified && !reviewReadError && <Alert style={{ marginBottom: 12 }} type="warning"
        message={reviewLoading ? '正在读取审核状态。'
          : review?.run_id ? '材料已修改，原审核结果待更新。'
          : '尚无审核结果，可导出当前材料明细。'} />}
        </div>
      <Splitter className="workbench-columns">
        <Splitter.Panel defaultSize={220} min={170} max="30%" collapsible>
          {materialTree}
        </Splitter.Panel>
        <Splitter.Panel min="50%">
      <section id="task-review-panel" className="task-reference-review workbench-center" aria-label="材料比对与复核">
        <Card>
          {loading && <span role="status">正在刷新任务…</span>}
          <Spin spinning={loading}>
            <div ref={setLoadingInert} aria-busy={loading}>
              <Tabs activeKey={activeTab} onChange={setActiveTab} items={tabItems} />
            </div>
          </Spin>
        </Card>
      </section>
        </Splitter.Panel>
      </Splitter>
        </div>
        </Splitter.Panel>
        <Splitter.Panel size={assistantCollapsed || assistantExpanded ? 0 : assistantWidth} min={assistantCollapsed || assistantExpanded ? 0 : 260}
          max="48%" resizable={!assistantCollapsed && !assistantExpanded}>
          <div hidden={assistantCollapsed} className={`workbench-assistant-shell${assistantExpanded ? ' is-expanded' : ''}`}>
            <WorkbenchAssistant taskCode={code} context={assistantContext}
              onAdoptSuggestion={canAdoptWithAudit && canCorrectFields && taskReady && !serverProcessing ? suggestion => {
                setAdoption(suggestion); setAdoptionDoc(null); setAdoptionField(null); setAdoptionValue(''); setAdoptionTouched(false); setAdoptionExpected(null)
              } : undefined}
              onCollapse={() => { setAssistantCollapsed(true); setAssistantExpanded(false) }}
              onExpand={() => { if (assistantExpanded && window.matchMedia('(max-width: 760px)').matches) setAssistantCollapsed(true); setAssistantExpanded(value => !value) }} expanded={assistantExpanded} />
          </div>
        </Splitter.Panel>
      </Splitter>
      {assistantExpanded && <button type="button" className="workbench-assistant-backdrop"
        aria-label="收回慧眼助手" onClick={() => { if (window.matchMedia('(max-width: 760px)').matches) setAssistantCollapsed(true); setAssistantExpanded(false) }} />}

      <Modal title="采纳慧眼建议到本案字段" open={!!adoption} onCancel={() => { if (!adoptionSaving) setAdoption(null) }}
        okText="确认保存" cancelText="取消" confirmLoading={adoptionSaving}
        okButtonProps={{ disabled: !canAdoptWithAudit || !canCorrectFields || serverProcessing || adoptionDoc == null || !adoptionField || !adoptionTouched || !adoptionExpected }}
        onOk={async () => {
          if (!adoption || adoptionDoc == null || !adoptionField || adoptionSaving || !adoptionExpected || !canAdoptWithAudit || !canCorrectFields || serverProcessing) return
          const generation = pageGeneration.current
          setAdoptionSaving(true)
          try {
            const updated = await api.updateDocFields(code, adoptionDoc, [{ field_key: adoptionField, value: adoptionValue,
              assistant_session_id: adoption.sessionId, assistant_message_id: adoption.messageId,
              assistant_expected_present: adoptionExpected.present, assistant_expected_value: adoptionExpected.value }])
            if (!isCurrentPage(generation)) return
            setDetail(updated); setAdoption(null); message.success('字段已保存；请按需要显式重审受影响项。')
          } catch (error) { if (isCurrentPage(generation)) message.error(apiErrorMessage(error, '保存未确认，请先刷新核对，勿重复提交。')) }
          finally { if (isCurrentPage(generation)) setAdoptionSaving(false) }
        }}>
        <p>请核对建议与引用，自行选择本案字段并填写要保存的值。</p>
        <details><summary>查看原建议与参考依据</summary><p style={{ whiteSpace: 'pre-wrap' }}>{adoption?.content}</p>
          <ul>{adoption?.citations.map((citation, index) => <li key={index}>{citation.label || citation.source || '参考依据'}{citation.page ? ` · 第 ${citation.page} 页` : ''}</li>)}</ul></details>
        <p>材料</p><Select aria-label="采纳目标材料" style={{ width: '100%' }} value={adoptionDoc ?? undefined}
          options={(detail?.documents ?? []).map(doc => ({ value: doc.id, label: materialDisplayName(doc, detail?.documents ?? []) }))}
          onChange={id => { setAdoptionDoc(id); setAdoptionField(null); setAdoptionValue(''); setAdoptionTouched(false); setAdoptionExpected(null) }} />
        <p>已有字段</p><Select aria-label="采纳目标字段" style={{ width: '100%' }} value={adoptionField ?? undefined}
          options={getRows(detail?.documents.find(doc => doc.id === adoptionDoc) ?? { fields: {}, field_decisions: {} } as DocumentOut)
            .filter(row => row.value == null || typeof row.value === 'string').map(row => ({ value: row.key, label: row.label }))}
          onChange={key => { setAdoptionField(key); setAdoptionTouched(false); const doc = detail?.documents.find(item => item.id === adoptionDoc)
            const row = doc && getRows(doc).find(item => item.key === key); setAdoptionExpected(doc ? { present: Object.prototype.hasOwnProperty.call(doc.fields ?? {}, key), value: doc.fields?.[key] ?? null } : null); setAdoptionValue(typeof row?.value === 'string' ? row.value : '') }} />
        <p>确认后的字段值</p><Input.TextArea aria-label="确认后的字段值" value={adoptionValue} onChange={event => { setAdoptionValue(event.target.value); setAdoptionTouched(true) }} rows={3} />
      </Modal>
      <PdfSourceViewer visible={pdf.pdfVisible} source={pdf.pdfSource} onClose={pdf.close}
        mode={pdf.pdfMode} documents={pdf.pdfDocuments.map(item => {
          const document = detail?.documents?.find(doc => doc.doc_code === item.doc_code)
          return { ...item, label: document ? materialDisplayName(document, detail?.documents ?? []) : item.label }
        })} onSelectDocument={pdf.selectDocument}
        onDownload={pdf.pdfSource?.pdf_file ? () => downloadDoc({
          doc_code: pdf.pdfSource?.doc_code || '原件', pdf_file: pdf.pdfSource?.pdf_file,
        }) : undefined}
        sidePanel={viewedDocument ? <ParsingEvidencePanel key={`${viewedDocument.doc_code}:${viewedDocument.pdf_file}`} documents={[viewedDocument]}
          onLocate={pdf.locateRow} onBrowseDocument={pdf.browseDocument}
          onSaveField={canCorrectFields ? saveFieldAndConfirm : undefined}
          onConfirmField={canCorrectFields ? (document, row) => confirmParsedField(document, row) : undefined} />
          : <Alert type="info" showIcon message="当前查看的原件不对应当前材料的识别字段。可继续查看或下载；如需核对当前材料，请关闭此窗口后从材料栏打开。" />} />


      {/* 经办人字段更正弹窗 */}
      {canSupplement && <Modal title={replacementTarget ? `替换${materialDisplayName(replacementTarget, detail?.documents ?? [])}` : '新增材料或补充说明'} open={supplementModalOpen} footer={null}
        width="min(760px, 94vw)" onCancel={() => setSupplementModalOpen(false)}
        styles={{ body: { maxHeight: '70vh', overflow: 'auto' } }}>
        {supplementForm}
      </Modal>}
      <Modal
        title={`更正字段：${editRow?.label ?? ''}`}
        open={!!editRow}
        onCancel={() => { if (!savingEdit) setEditRow(null) }}
        onOk={() => void saveEdit()}
        confirmLoading={savingEdit}
        cancelButtonProps={{ disabled: savingEdit }}
        closable={!savingEdit}
        maskClosable={!savingEdit}
        keyboard={!savingEdit}
        okText="保存修改"
        cancelText="取消"
        width={760}
        destroyOnHidden
      >
        <p className="muted" style={{ marginBottom: 8 }}>
          修改抓取到的识别值。内容较长（多个借款人、多行地址、明细行）时可直接换行书写，输入框会随内容自动变高。保存后保留原审核结果，可在审核页选择重审受影响项或全部重新审核。
        </p>
        <Input.TextArea
          value={editValue}
          readOnly={savingEdit}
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
