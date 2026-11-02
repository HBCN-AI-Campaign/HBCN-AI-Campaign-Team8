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
  Empty,
  Form,
  Input,
  Modal,
  Row,
  Space,
  Statistic,
  Select,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Upload,
} from 'antd'
import {
  ArrowLeftOutlined,
  CheckOutlined,
  DownloadOutlined,
  EditOutlined,
  EyeOutlined,
  FileDoneOutlined,
  InboxOutlined,
  MailOutlined,
  PaperClipOutlined,
  ReloadOutlined,
  RollbackOutlined,
  SendOutlined,
} from '@ant-design/icons'
import type { ColumnsType } from 'antd/es/table'
import { useAuthStore } from '@/stores/auth'
import { api } from '@/api'
import { checkText, checkType, DIMENSION_NAME, fmt, statusText, statusType, typeLabel } from '@/utils'
import PdfSourceViewer from '@/components/PdfSourceViewer'
import type { CheckResult, DocumentOut, ExecutionInfo, FieldSource } from '@/types'
import { useChecks, toRows, type RowData } from './task-object/hooks/useChecks'
import { useBusinessReview } from './task-object/hooks/useBusinessReview'
import { usePdfLocator } from './task-object/hooks/usePdfLocator'
import { useSupplement } from './task-object/hooks/useSupplement'
import { useObjectGraph } from './task-object/hooks/useObjectGraph'
import MaterialSidebar from './task-object/MaterialSidebar'
import BusinessReviewPanel from './task-object/BusinessReviewPanel'
import ParsingEvidencePanel, { type FieldRow } from './task-object/ParsingEvidencePanel'
import { summarizeFieldResolution, type FieldResolutionSummary } from './task-object/fieldResolution'
import FieldResolutionNotice from './task-object/FieldResolutionNotice'
import { findingNeedsAction, reviewVersionKey, summarizeReview } from './task-object/reviewSnapshot'
import GlossaryText from './task-object/glossary/GlossaryText'
import { useGlossary } from './task-object/glossary/useGlossary'

const statColor: Record<string, string> = {
  pass: 'var(--green)',
  fail: 'var(--red)',
  warn: 'var(--amber)',
}

export default function TaskObjectView({ taskCode }: { taskCode?: string } = {}) {
  const { code: routeCode = '' } = useParams<{ code: string }>()
  const code = taskCode ?? routeCode
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const requestedTab = searchParams.get('tab')
  const { message } = AntdApp.useApp()
  const role = useAuthStore((s) => s.role)
  const displayName = useAuthStore((s) => s.displayName)
  const userId = useAuthStore((s) => s.userId)
  const { review, loading: reviewLoading, error: reviewReadError, load: loadReview, applyReview } = useBusinessReview(code)
  const reviewLoaded = !reviewLoading && review !== null
  const reviewVerified = reviewLoaded && review.is_current
  const reviewFindings = review?.findings ?? []
  const reviewPending = reviewFindings.filter(findingNeedsAction).length
  const reviewVersion = useMemo(() => review ? reviewVersionKey(review) : '', [review])
  const [refreshingParsing, setRefreshingParsing] = useState(false)
  const [resolvingFieldsWithAi, setResolvingFieldsWithAi] = useState(false)
  const [fieldResolutionError, setFieldResolutionError] = useState<string | null>(null)
  const [fieldResolutionNotice, setFieldResolutionNotice] = useState<FieldResolutionSummary | null>(null)
  const reviewFieldErrors = review?.decision_model?.field_resolution?.errors ?? []
  const previousExecution = useRef<{ code: string; execution: ExecutionInfo | null } | null>(null)
  const canReview = role === 'reviewer'
  // 审核人（终审）默认进「最终结论」页；经办人（初审）默认进「智能审核」页。
  const defaultTab = canReview ? 'final' : 'review'
  const [activeTab, setActiveTab] = useState(() =>
    requestedTab && ['parsing-evidence', 'review', 'final'].includes(requestedTab) ? requestedTab : defaultTab)
  useEffect(() => {
    setActiveTab(requestedTab && ['parsing-evidence', 'review', 'final'].includes(requestedTab) ? requestedTab : defaultTab)
  }, [code, requestedTab, defaultTab])
  const [selectedDocumentId, setSelectedDocumentId] = useState<number | null>(null)
  const [processReportPreviewHtml, setProcessReportPreviewHtml] = useState<string | null>(null)
  const [processReportPreviewError, setProcessReportPreviewError] = useState<string | null>(null)
  const [processReportPreviewLoading, setProcessReportPreviewLoading] = useState(false)
  // 术语解释：命中索引用于规则说明文字的就地高亮；仅审核人员用到（卡片在右栏按 canReview 渲染）。
  const glossary = useGlossary()

  const checks = useChecks(code, displayName, message, reviewPending, reviewFindings, reviewVerified, reviewVersion, reviewLoaded)
  const {
    detail,
    setDetail,
    results,
    loading,
    loadError,
    acting,
    comment,
    setComment,
    mail,
    setMail,
    mailStale,
    mailKind,
    setMailKind,
    clarifications,
    archiveClarification,
    insertClarificationSummary,
    reviewers,
    assignedReviewerId,
    setAssignedReviewerId,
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
  const reviewExecution = review?.execution ?? (detail?.task_code === code ? detail.execution : null) ?? null
  const serverProcessing = ['queued', 'running'].includes(reviewExecution?.status ?? '')

  const pdf = usePdfLocator(detail, message)
  const supp = useSupplement(code, (d, supplemented) => {
    setDetail(d)
    void refreshResults().catch(() => {})
    void loadReview(false, true)
    // 补件提交并重核成功后，离开上传页，回到「识别与证据」查看最新材料（含补件）
    if (supplemented) setActiveTab('parsing-evidence')
  }, message, () => setActiveTab('parsing-evidence'), reviewLoaded
    ? review.current_supplement_digest ?? review.current_input_digest ?? '' : '')

  // 对象链路图 + 支付指令↔支持性材料匹配 + 节点状态灯
  const graph = useObjectGraph(detail, results)

  // 补件由创建者（owner）自主发起：看完智能审核结果自行判断是否需要补件。
  // 四态设计：仅「待复核(to_recheck)」与「已完成(completed)」不可补件；
  // 其余（待处理 / 智能审核中，底层均为 pending）均可补件。任务完成前一直有效。
  // 任务级权限（与后端 security.py 的 can_write / can_finalize 对齐）：
  //  - owner（创建者，detail.submitted_by）：拥有全部经办写权限（改字段/核实/跑核对/补件/起草A·B草稿/提交终审）；
  //  - assignedReviewer（被指派复核者，detail.assigned_reviewer_id）：对任务只读，另加「终审决定」
  //    （退回 / 微调最终结论草稿并放行归档）——不参与经办写动作；
  //  - 其他登录用户：只读。
  const isTaskOwner = !!detail && detail.submitted_by != null && detail.submitted_by === userId
  const isAssignedReviewer = !!detail && detail.assigned_reviewer_id != null && detail.assigned_reviewer_id === userId
  const canSupplement = isTaskOwner
    && detail?.status !== 'to_recheck' && detail?.status !== 'completed'
  // 经办写动作：仅 owner。且一旦**真正提交终审**（已指派复核者 + 待复核）或已归档（completed），
  // 经办人不宜再编辑。注意：仅 status===to_recheck 但 assigned_reviewer_id 为空，属历史脏数据，
  // 不应锁定 owner —— 必须同时满足"已指派复核者"才视为提交终审。
  const ownerEditLocked =
    detail?.status === 'completed' ||
    (detail?.status === 'to_recheck' && detail?.assigned_reviewer_id != null)
  const canWrite = isTaskOwner && !ownerEditLocked
  // 微调 B 类「最终结论」草稿：owner（提交前）或被指派复核者（终审时）。
  const canEditFinalDraft = (isTaskOwner && !ownerEditLocked) || isAssignedReviewer
  // 终审决定（退回 / 归档）：仅被指派复核者。
  const canFinalize = isAssignedReviewer
  const reviewSummary = summarizeReview(reviewFindings, reviewLoaded, reviewVerified)
  const decisionHint = reviewSummary.hint
  const [submittingReview, setSubmittingReview] = useState(false)

  // B 类最终结论：经办人把任务提交给指定复核者终审（写入 assigned_reviewer_id，状态→待终审）
  const doSubmitReview = async () => {
    if (!assignedReviewerId) {
      message.warning('请先选择终审审核人')
      return
    }
    setSubmittingReview(true)
    try {
      const updated = await api.submitReview(code, assignedReviewerId, comment)
      // submit-review 返回 TaskOut（无 documents/result_counts）；只合并任务级字段，保留明细
      setDetail((prev) => prev ? {
        ...prev,
        status: updated.status,
        assigned_reviewer_id: updated.assigned_reviewer_id,
        submitted_by: updated.submitted_by,
        review_comment: updated.review_comment,
        supplement_note: updated.supplement_note,
      } : prev)
      message.success('已提交终审，任务已指派给选定审核人')
    } catch {
      // 共享拦截器会提示后端错误
    } finally {
      setSubmittingReview(false)
    }
  }

  const downloadBusinessReport = async () => {
    try {
      const blob = await api.downloadBusinessReviewReport(code)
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
    try {
      const blob = await api.downloadBusinessReviewProcessReport(code)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = `business-review-process-${code}.html`
      document.body.appendChild(link)
      link.click()
      link.remove()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
      message.success('审核过程报告已下载；报告含未决项，不构成审批结论')
    } catch {
      // The shared API interceptor displays the server error.
    }
  }

  const closeProcessReportPreview = () => {
    setProcessReportPreviewHtml(null)
    setProcessReportPreviewError(null)
  }

  const previewBusinessProcessReport = async () => {
    setProcessReportPreviewLoading(true)
    setProcessReportPreviewError(null)
    try {
      const blob = await api.downloadBusinessReviewProcessReport(code)
      setProcessReportPreviewHtml(await blob.text())
    } catch {
      setProcessReportPreviewError('审核过程报告暂时无法查看，请稍后重试或下载报告文件。')
      message.error('审核过程报告查看失败')
    } finally {
      setProcessReportPreviewLoading(false)
    }
  }

  // 初始加载：详情 + 结果
  useEffect(() => {
    setSelectedDocumentId(null)
    void load().catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code])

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
  // 字段编辑（经办人/审核人皆可更正抓取内容）
  const [editRow, setEditRow] = useState<{
    docId: number
    fieldKey: string
    label: string
  } | null>(null)
  const [editValue, setEditValue] = useState('')
  const [savingEdit, setSavingEdit] = useState(false)
  const [savingInline, setSavingInline] = useState(false)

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
    if (!editRow) return
    setSavingEdit(true)
    try {
      const updated = await api.updateDocFields(code, editRow.docId, [
        { field_key: editRow.fieldKey, value: parseFieldValue(editValue) },
      ])
      setDetail(updated) // 后端已自动重跑核对
      setEditRow(null)
      await Promise.all([refreshResults(), loadReview(false, true)])
      message.success('已更新并自动重新核对')
    } catch {
      await refreshSnapshot(true)
      message.warning('字段保存响应未确认，已尝试读取最新结果；未重复提交，请核对后再操作。')
    } finally {
      setSavingEdit(false)
    }
  }

  /** 核对面板里就地改完值后提交：先存新值（后端会自动重跑核对），再按原口径尝试确认。
   *  以前是先弹窗写"文件里的原始值"再保存，列表里显示的却是整理成人话的版本，两边对不上；
   *  现在值和显示就在同一处，存下去的就是看到的。 */
  const saveFieldAndConfirm = async (document: DocumentOut, row: FieldRow, value: unknown) => {
    if (savingInline) return   // 连点两次不要提交两次
    setSavingInline(true)
    try {
      const updated = await api.updateDocFields(code, document.id, [{ field_key: row.key, value }])
      setDetail(updated)
      await Promise.all([refreshResults(), loadReview(false, true)])
      message.success('已保存新值并重新核对')
      const fresh = updated.documents.find((item) => item.id === document.id) ?? document
      await confirmParsedField(fresh, row)
    } catch {
      await refreshSnapshot(true)
      message.warning('字段保存响应未确认，已尝试读取最新结果；未重复提交，请核对后再操作。')
      throw new Error('FIELD_SAVE_UNCONFIRMED')
    } finally {
      setSavingInline(false)
    }
  }

  const confirmParsedField = async (document: DocumentOut, row: FieldRow) => {
    const source = fieldSource(document, row.key, row.machine.source)
    if (!source?.page || !source.bbox) {
      message.warning('缺少有效页码或坐标，无法把该值确认成可信事实')
      return
    }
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
      setDetail(updated)
      await Promise.all([refreshResults(), loadReview(false, true)])
      message.success('字段已确认，并刷新规则与审核状态')
    } catch {
      await refreshSnapshot(true)
      message.warning('字段核实响应未确认，已尝试读取最新结果；未重复提交。')
    }
  }

  const refreshSnapshot = async (afterChange = false) => {
    setRefreshingParsing(true)
    try {
      const [, snapshot] = await Promise.all([load(), loadReview(false, afterChange)])
      if (snapshot) message.success('已读取最新字段与审核状态')
    } catch {
      // Shared API interceptor displays the server error.
    } finally {
      setRefreshingParsing(false)
    }
  }

  const resolveFieldsWithAi = async (documentId?: number) => {
    if (resolvingFieldsWithAi || refreshingParsing || serverProcessing) return
    setFieldResolutionError(null)
    setFieldResolutionNotice(null)
    setResolvingFieldsWithAi(true)
    try {
      const response = await api.refreshParsing(code, documentId != null ? { documentId } : undefined)
      setDetail(response.task)
      await Promise.all([refreshResults(), loadReview(false, true)])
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
      if (axios.isAxiosError(error) && ['ECONNABORTED', 'ETIMEDOUT'].includes(error.code || '')) {
        await refreshSnapshot(true)
        setFieldResolutionError('AI 补全等待超时；服务可能仍在处理，请刷新任务查看结果后再决定是否重试。')
      } else if (axios.isAxiosError(error) && error.response?.status) {
        setFieldResolutionError(`AI 补全未完成（HTTP ${error.response.status}）；当前任务和离线识别结果已保留。`)
      } else {
        setFieldResolutionError('AI 补全未完成；当前任务和离线识别结果已保留，可稍后重试。')
      }
    } finally {
      setResolvingFieldsWithAi(false)
    }
  }

  const detailColumns: ColumnsType<RowData> = [
    { title: '项目', dataIndex: 'label', width: 180 },
    {
      title: '值',
      dataIndex: 'value',
      render: (v: string, row) => {
        const editable = canWrite && !!(row.source?.doc_id && row.source?.field_key)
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
  const visibleChecks = selectedMaterial ? results.filter((rule) =>
    rule.doc1_type === selectedMaterial.type_code || rule.doc2_type === selectedMaterial.type_code
    || rule.detail.some((row) => {
      const source = row[3]
      return source && typeof source === 'object'
        && (source.doc_id === selectedMaterial.id || source.doc_code === selectedMaterial.doc_code)
    })
    // Rules with no material metadata remain visible rather than silently disappearing.
    || (!rule.doc1_type && !rule.doc2_type)) : results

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
      // 一行取组内最严重的判定：不通过 > 提示 > 不适用 > 通过
      if ((STATUS_RANK[r.status] ?? 0) > (STATUS_RANK[g.status] ?? 0)) g.status = r.status
    }
    return [...groups.values()]
      .sort((a, b) => (a.no || 999) - (b.no || 999))
      .map((g) => ({ ...g, items: g.items.slice().sort((a, b) => (a.sub_no || 0) - (b.sub_no || 0)) }))
  }

  const ruleGroups = groupByRuleNo(visibleChecks)

  // 统计严格按「规则序号」计：一个规则序号计 1 项，状态取该序号下最严重的一条明细。
  // 「原件识别待核实」这类无规则序号的技术提示仍在列表中展示，但不计入统计。
  // 兼容旧数据：本版之前落库的记录 rule_no 全为 0，此时退回按明细逐条计数，
  // 否则统计会全部显示 0（DDL 加了列但没有回填的库就是这个状态）。
  const numberedGroups = ruleGroups.filter((g) => g.no > 0)
  const countedGroups = numberedGroups.length ? numberedGroups : ruleGroups
  const groupCounts = countedGroups.reduce<Record<string, number>>((acc, g) => {
    acc[g.status] = (acc[g.status] || 0) + 1
    return acc
  }, {})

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

  const renderSubRule = (r: CheckResult) => (
    <div className="sub-rule" key={r.rule_id}>
      <div className="sub-rule-head">
        <Tag color={checkType(r.status)} style={{ marginRight: 8 }}>{checkText(r.status)}</Tag>
        <span className="rname">{r.rule_name}</span>
      </div>
      {r.why && (
        <div className="why">
          <strong>判定说明：</strong>
          {/* 就地高亮说明文字里的专业术语（点击/悬浮查看释义）；审核人员与经办人均可见。 */}
          <GlossaryText as="span" text={r.why} index={glossary} />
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
      {r.suggestion && (
        <div className="sug">
          <strong>处理建议：</strong>
          <GlossaryText as="span" text={r.suggestion} index={glossary} />
        </div>
      )}
    </div>
  )

  const renderRuleChecks = (groups: RuleNoGroup[]) => groups.length ? (
    <Collapse accordion
      items={groups.map((g) => ({
        key: g.key,
        label: (
          <span>
            <Tag color={checkType(g.status)} style={{ marginRight: 10 }}>
              {checkText(g.status)}
            </Tag>
            <span className="rname">{g.name}</span>
            <Tag style={{ marginLeft: 10 }}>
              {DIMENSION_NAME[g.dimension]}
            </Tag>
            {g.items.length > 1 && <span className="muted" style={{ marginLeft: 8 }}>{g.items.length} 条明细</span>}
          </span>
        ),
        children: <div className="sub-rules">{g.items.map(renderSubRule)}</div>,
      }))}
    />
  ) : <Empty description="暂无对应检查结果" />

  const rulesTab = (
    <>
      {selectedMaterial && <div className="selected-material-head">
        <Tag color="blue" className="selected-material-tag">正在审核：{typeLabel(selectedMaterial.type_code)} · {selectedMaterial.doc_code}</Tag>
        <Button size="small" onClick={() => setSelectedDocumentId(null)}>显示全案核对</Button>
      </div>}
      <p className="muted">原规则结果（包含单份材料与专项检查，保留原始判定；当前审核结论见顶部与待处理事项）</p>
      <div className="tab-head">
        <Space size="large" wrap>
          <Statistic title="通过" value={groupCounts.pass || 0} valueStyle={{ color: statColor.pass }} />
          <Statistic title="不通过" value={groupCounts.fail || 0} valueStyle={{ color: statColor.fail }} />
          <Statistic title="提示" value={groupCounts.warn || 0} valueStyle={{ color: statColor.warn }} />
          <Statistic title="不适用" value={groupCounts.skip || 0} valueStyle={{ color: 'var(--text-secondary)' }} />
          <Statistic title="合计" value={countedGroups.length} />
          {numberedGroups.length > 0 && ruleGroups.length > numberedGroups.length && (
            <span className="muted" style={{ alignSelf: 'flex-end', paddingBottom: 6 }}>
              另有 {ruleGroups.length - numberedGroups.length} 项技术提示未计入
            </span>
          )}
          {numberedGroups.length === 0 && ruleGroups.length > 0 && (
            <span className="muted" style={{ alignSelf: 'flex-end', paddingBottom: 6 }}>
              本任务结果未含规则序号，按明细逐条统计
            </span>
          )}
        </Space>
      </div>
      <p className="muted">展开核对项查看原因与证据。缺少材料关联信息的全案规则仍保留展示；点击“定位原文”后才打开原件。</p>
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
        <h3>其他交叉核对（未提供双方类型） <Tag>{orphanGroups.length} 项</Tag></h3>
        {renderRuleChecks(orphanGroups)}
      </section>}
    </>
  )

  const reviewTab = (
    <div className="review-tab-layout">
      <section className="review-rules-column" aria-label="规则核对">
        {rulesTab}
      </section>
      <aside className="review-actions-column" aria-label="审核待处理事项">
        <Card size="small" title="待处理事项" className="review-actions-card">
          <p className="muted review-actions-intro">规则内的 AI 参考、人工核实和补件事项都在这里汇总。处理后会与中间规则同步。</p>
          <BusinessReviewPanel
            code={code}
            review={review}
            loading={reviewLoading}
            onRefresh={loadReview}
            documents={detail?.documents ?? []}
            canReview={canWrite}
            onProcessingFinished={load}
            onLocate={pdf.locateRow}
            onReviewChanged={applyReview}
          />
        </Card>
      </aside>
    </div>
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

  // 补件卡（客户澄清 A 子tab 内、草稿下方）：创建者自主提交补件。
  // 客户发来补件材料后，由创建者上传并附说明；任务完成前一直可用。
  const supplementCard = (
    <Card size="small" style={{ marginTop: 16 }}
      title={<span><PaperClipOutlined style={{ verticalAlign: -2 }} /> 提交补件材料</span>}>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 14 }}
        message="客户发来补件材料后，在此上传并附补件说明，提交后将重跑整个任务的规则核对。"
      />
      {detail?.review_comment && (
        <Card
          size="small"
          style={{ marginBottom: 14 }}
          title={<span><RollbackOutlined style={{ verticalAlign: -2 }} /> 复核人退回意见</span>}
        >
          <div className="supp-comment">{detail.review_comment}</div>
        </Card>
      )}
      {!supp.inputDigest && (
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="当前材料版本未取得，请刷新后再操作。" />
      )}
      <Upload.Dragger
        multiple
        accept="application/pdf,.pdf"
        beforeUpload={() => false}
        fileList={supp.suppFileList}
        disabled={supp.supping || supp.parsing}
        onChange={supp.onSuppUploadChange}
      >
        <p className="ant-upload-drag-icon"><InboxOutlined /></p>
        <p className="ant-upload-text">点击或拖拽上传补件材料</p>
        <p className="ant-upload-hint">支持一次上传多个 PDF。识别后提交，将只记录本次补件文件，并重跑整个任务的规则核对。</p>
      </Upload.Dragger>
      {(supp.parsing || supp.parseProgress) && (
        <Alert
          type="info"
          showIcon
          style={{ marginTop: 12 }}
          message={supp.parseProgress || '材料已提交，正在排队解析'}
          description={supp.parseRunId ? `解析任务编号：${supp.parseRunId}` : undefined}
        />
      )}
      {supp.parsed && !supp.parsing && (
        <Alert
          type="success"
          showIcon
          style={{ marginTop: 12 }}
          message={`识别完成，共 ${supp.parsed.documents.length} 份补件单据，可提交核对`}
        />
      )}
      <Input.TextArea
        value={supp.suppNote}
        rows={3}
        placeholder="补件说明（可空；可记录本次补充或更正内容）"
        style={{ margin: '12px 0' }}
        onChange={(e) => supp.setSuppNote(e.target.value)}
      />
      <Button
        type="primary"
        style={{ width: '100%' }}
        icon={<SendOutlined />}
        loading={supp.supping || supp.parsing}
        disabled={!supp.suppFiles.length || !supp.inputDigest || supp.supping || supp.parsing}
        onClick={() => void supp.doSupplement()}
      >
        上传补件并重新核对
      </Button>
    </Card>
  )

  // ======= 回复草稿编辑卡（A 类 / B 类复用）=======
  // A 类（客户澄清）：仅 owner 且未锁定可编辑；
  // B 类（最终结论）：owner（提交前）或被指派复核者（终审微调）可编辑。
  const draftEditable = mailKind === 'final' ? canEditFinalDraft : canWrite
  // 只读原因（用于提示文案，区分三种情形）：
  const draftReadOnlyReason = (() => {
    if (draftEditable) return null
    if (isTaskOwner && ownerEditLocked) {
      return detail?.status === 'completed'
        ? '本任务已终审归档，草稿不可再编辑。'
        : '本任务已提交终审，正等待复核者处理；提交后经办人暂不编辑草稿。如需修改，请待复核者退回。'
    }
    if (isAssignedReviewer && mailKind === 'clarification') {
      return '客户澄清历史归经办人所有，复核者仅可查看，不参与经办编辑。'
    }
    return '你不是本任务的创建者，也未被指派为本任务的复核者，仅可查看草稿，不能编辑或提交。'
  })()
  const draftEditorCard = (
    <Card size="small" title={mailKind === 'final' ? '最终结论草稿' : '客户澄清草稿'}>
      <Alert type="info" showIcon style={{ marginBottom: 16 }} message="草稿预览 · 不自动发送"
        description={mailKind === 'final'
          ? '最终结论由经办人起草、提交指定审核人终审；审核人可微调后放行。草稿依据当前有效审核版本生成，人工修改会保留。'
          : '客户澄清/补件邮件可多轮发出，归档后进入下方历史。草稿依据当前有效审核版本生成，人工修改会保留。'} />
      {mailStale && <Alert type="warning" showIcon style={{ marginBottom: 16 }}
        message="审核版本已变化，当前草稿未对应最新结果"
        description="已保留人工编辑内容；请对照当前审核结果，保存需要的修改后重新生成草稿。" />}
      {draftReadOnlyReason && <Alert type="info" showIcon style={{ marginBottom: 16 }}
        message="只读模式"
        description={draftReadOnlyReason} />}
      <Space wrap style={{ marginBottom: 16 }}>
        <span>邮件语言</span>
        <Select aria-label="邮件语言" value={mailLanguage} style={{ width: 160 }}
          options={[{ value: 'en', label: '英文' }, { value: 'zh', label: '中文' }]}
          onChange={setMailLanguage} />
        {mailKind === 'final' && (
          <>
            <span>指定审核人</span>
            <Select aria-label="指定审核人" value={assignedReviewerId ?? undefined} style={{ width: 200 }}
              placeholder="选择终审审核人"
              disabled={!isTaskOwner || ownerEditLocked}
              options={reviewers.map((r) => ({ value: r.id, label: r.display_name }))}
              onChange={(v) => setAssignedReviewerId(v)} />
          </>
        )}
        <span className="muted">切换后点击重新生成草稿</span>
      </Space>
      <Form labelCol={{ flex: '72px' }} labelAlign="left">
        <Form.Item label="收件人">
          <Input aria-label="邮件收件人" placeholder={mailKind === 'final' ? '默认指定审核人，可修改' : '请填写并核对实际客户收件人'}
            value={mail.to} disabled={!draftEditable} onChange={(e) => setMail({ ...mail, to: e.target.value })} />
        </Form.Item>
        <Form.Item label="主题">
          <Input aria-label="邮件主题" value={mail.subject} disabled={!draftEditable} onChange={(e) => setMail({ ...mail, subject: e.target.value })} />
        </Form.Item>
        <Form.Item label="正文">
          <Input.TextArea aria-label="邮件正文" value={mail.body} rows={14} disabled={!draftEditable}
            onChange={(e) => setMail({ ...mail, body: e.target.value })} />
        </Form.Item>
      </Form>
      <div style={{ textAlign: 'right' }}>
        <Space wrap>
          {mailKind === 'final' && clarifications.length > 0 && (
            <Button icon={<PaperClipOutlined />} disabled={!draftEditable} onClick={insertClarificationSummary}>插入澄清历史摘要</Button>
          )}
          <Button icon={<DownloadOutlined />} onClick={downloadMail}>下载草稿 .eml</Button>
          <Button icon={<ReloadOutlined />} disabled={!draftEditable} onClick={() => Modal.confirm({
            title: '重新生成将替换当前主题和正文', content: '收件人会保留；请先保存需要保留的手工修改。',
            okText: '替换草稿', cancelText: '取消', onOk: genMail,
          })}>重新生成草稿</Button>
          {mailKind === 'clarification' && isTaskOwner && !ownerEditLocked && (
            <Button type="primary" icon={<FileDoneOutlined />} onClick={archiveClarification}>归档为一轮澄清</Button>
          )}
          {mailKind === 'final' && isTaskOwner && !ownerEditLocked && (
            <Button type="primary" icon={<SendOutlined />} loading={submittingReview}
              disabled={!assignedReviewerId || submittingReview}
              onClick={() => Modal.confirm({
                title: '提交终审',
                content: '将把本任务指派给选定审核人终审，任务状态流转到「待终审」。提交后审核人可微调最终结论并放行归档；提交后经办人不再编辑。',
                okText: '确认提交', cancelText: '取消', onOk: doSubmitReview,
              })}>提交终审</Button>
          )}
          <Button type="primary" icon={<SendOutlined />} onClick={() => void copyMail()}>复制邮件内容</Button>
        </Space>
      </div>
    </Card>
  )

  // A 类客户澄清历史（归经办人所有；审核人只读）
  const clarificationHistoryCard = (
    <Card size="small" style={{ marginTop: 16 }}
      title={<span><MailOutlined style={{ verticalAlign: -2 }} /> 客户澄清历史 <Tag>{clarifications.length} 轮</Tag></span>}>
      {!clarifications.length ? (
        <Empty description={canReview ? '经办人尚未归档任何客户澄清' : '尚无历史；起草并「归档为一轮澄清」后在此显示'} imageStyle={{ height: 60 }} />
      ) : (
        <Collapse size="small" items={clarifications.map((round) => ({
          key: String(round.seq),
          label: `第 ${round.seq} 轮 · ${round.createdAt.slice(0, 10)} · ${round.authorName} · ${round.subject}`,
          children: (
            <div>
              <p className="muted" style={{ margin: '0 0 6px' }}>收件人：{round.to || '（未填写）'}</p>
              <pre style={{ whiteSpace: 'pre-wrap', margin: 0, fontFamily: 'inherit' }}>{round.body}</pre>
            </div>
          ),
        }))} />
      )}
      {canReview && <p className="muted" style={{ marginTop: 8 }}>该历史归经办人所有，审核人仅可查看。</p>}
    </Card>
  )

  const finalTab = (
    <>
    {canReview && detail?.status === 'completed' && <Space style={{ marginBottom: 12 }}>
      <Button icon={<DownloadOutlined />} onClick={() => void downloadBusinessReport()}>
        下载最终审核报告
      </Button>
    </Space>}
    {detail?.status !== 'completed' && <Space style={{ marginBottom: 12 }} wrap>
      <Button icon={<EyeOutlined />} loading={processReportPreviewLoading}
        onClick={() => void previewBusinessProcessReport()}>
        查看审核过程报告（含未决项）
      </Button>
      <Button icon={<DownloadOutlined />} onClick={() => void downloadBusinessProcessReport()}>
        下载审核过程报告（含未决项）
      </Button>
    </Space>}
    <Row gutter={16}>
      <Col xs={24} xl={canReview ? 14 : 24}>
        <Tabs activeKey={mailKind} onChange={(k) => setMailKind(k as typeof mailKind)} items={[
          {
            key: 'clarification',
            label: '客户澄清（A）',
            children: (
              <>
                {/* 审核人对客户澄清草稿只读历史；经办人可编辑并归档 */}
                {!canReview && draftEditorCard}
                {canSupplement && supplementCard}
                {clarificationHistoryCard}
              </>
            ),
          },
          {
            key: 'final',
            label: '最终结论（B）',
            children: (
              <>
                {draftEditorCard}
                <Card size="small" style={{ marginTop: 16 }}
                  title={<div className="attach-head">
                    <span><PaperClipOutlined style={{ verticalAlign: -2 }} /> 附件原文（手动添加）</span>
                    <Checkbox checked={includeAttachments} onChange={(e) => setIncludeAttachments(e.target.checked)}>
                      生成时列出拟附材料清单
                    </Checkbox>
                  </div>}>
                  {!detail?.documents?.length ? (
                    <Empty description="本任务暂无单据" imageStyle={{ height: 60 }} />
                  ) : (
                    <Table rowKey="id" columns={attachColumns} dataSource={detail.documents}
                      size="small" bordered pagination={false} />
                  )}
                  <p className="attach-tip">
                    共 {attachableDocs.length} 份可随附原件。发送前请将上述 PDF 作为附件一并添加。
                  </p>
                </Card>
              </>
            ),
          },
        ]} />
      </Col>

      {canReview && (
      <Col xs={24} xl={10}>
        <Card size="small" title="终审决定">
          <Alert
            type={decisionHint.type}
            showIcon
            style={{ marginBottom: 14 }}
            message={decisionHint.message}
          />
          {!canFinalize && (
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 14 }}
              message={detail?.assigned_reviewer_id == null
                ? '本任务尚未由经办人提交终审，暂无指派复核者，当前仅可查看。'
                : '本任务已指派给其他复核者终审，你当前仅可查看，不能退回或归档。'}
            />
          )}
          <Input.TextArea
            value={comment}
            rows={4}
            placeholder="终审意见 / 退回说明（将同步给经办人）"
            style={{ marginBottom: 12 }}
            disabled={!canFinalize}
            onChange={(e) => setComment(e.target.value)}
          />
          <Button
            danger
            type="primary"
            style={{ width: '100%', marginBottom: 10 }}
            icon={<RollbackOutlined />}
            loading={acting}
            disabled={!canFinalize || acting || detail?.status === 'completed'}
            onClick={() => void doReturn()}
          >
            退回初审人修改
          </Button>
          <Button
            type="primary"
            style={{ width: '100%', background: 'var(--green)', borderColor: 'var(--green)' }}
            icon={<CheckOutlined />}
            loading={acting}
            disabled={!canFinalize || acting || !reviewSummary.available || detail?.status === 'completed' || reviewPending > 0}
            onClick={() => Modal.confirm({ title: '终审通过并归档', content: '后端将再次校验权限、审核版本、硬规则和必需证据，并留下审核记录。', okText: '确认放行', cancelText: '取消', onOk: doComplete })}
          >
            微调后放行，归档
          </Button>
        </Card>
      </Col>
      )}
    </Row>
    </>
  )

  const processReportPreview = (
    <Modal title="审核过程报告（含未决项）" open={!!processReportPreviewHtml || !!processReportPreviewError}
      onCancel={closeProcessReportPreview} footer={null} width="min(1200px, 92vw)" destroyOnHidden>
      {processReportPreviewError
        ? <Alert type="error" showIcon message={processReportPreviewError} />
        : processReportPreviewHtml
          ? <iframe title="审核过程报告预览" srcDoc={processReportPreviewHtml} sandbox=""
              style={{ width: '100%', height: '70vh', border: 0 }} />
          : <Alert type="info" showIcon message="正在加载审核过程报告……" />}
    </Modal>
  )

  const tabItems = [
    {
      key: 'parsing-evidence',
      label: <span className="tab-label"><EyeOutlined /> 识别与证据</span>,
      children: <>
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
            disabled={!canWrite || refreshingParsing || serverProcessing} onClick={() => void resolveFieldsWithAi(selectedMaterial?.id)}>重新识别字段</Button>}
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
        <ParsingEvidencePanel key={selectedDocumentId ?? 'all'} documents={(detail?.documents ?? []).filter(
          (doc) => selectedDocumentId == null || doc.id === selectedDocumentId)} onLocate={pdf.locateRow}
        onBrowseDocument={pdf.browseDocument}
        editable={canWrite}
        onSaveField={(document, row, value) => saveFieldAndConfirm(document, row, value)}
        onConfirmField={(document, row) => void confirmParsedField(document, row)} /></>,
    },
    {
      key: 'review',
      label: (
        <span className="tab-label">
          <FileDoneOutlined /> 智能审核
          {results.some((item) => item.status === 'fail') &&
            <Badge count={results.filter((item) => item.status === 'fail').length} />}
        </span>
      ),
      children: reviewTab,
    },
    {
      key: 'final',
      label: (
          <span className="tab-label">
          <MailOutlined /> 最终结论
        </span>
      ),
      children: finalTab,
    },
  ]

  if (loadError) return <Alert type="error" showIcon message="任务详情或核对结果暂不可用"
    description="暂时无法确认当前任务状态，请刷新后查看，勿重复提交。"
    action={<Button onClick={() => void load().catch(() => {})}>刷新任务详情</Button>} />

  return (
    <div>
      <div
        className="page-head"
        style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', marginBottom: 12 }}
      >
        <div>
          <div className="title-row">
            <Button type="text" icon={<ArrowLeftOutlined />} onClick={() => navigate('/dashboard')}>
              返回我的待办
            </Button>
            <h2>{code}</h2>
            <Tag color={!reviewSummary.available ? 'default' : reviewSummary.counts.fail > 0 ? 'error' : reviewSummary.pending ? 'warning' : 'success'} className="hdr-redline">
              <Badge color={!reviewSummary.available ? 'gray' : reviewSummary.counts.fail > 0 ? 'red' : reviewSummary.pending ? 'orange' : 'green'} />
              {reviewSummary.label}
            </Tag>
            {detail?.customer_name && (
              <span className="hdr-customer">客户：{detail.customer_name}</span>
            )}
            {detail && !detail.customer_name && <Tag color="warning">待关联客户</Tag>}
            {detail && <Tag color={statusType(detail.status)}>{statusText(detail.status, role)}</Tag>}
          </div>
          {detail && (
            <div className="hdr-facts">
              {graph.headerFacts.contractNo && (
                <span className="hf">贷款合同号 <b>{graph.headerFacts.contractNo}</b></span>
              )}
              {graph.headerFacts.facilityAmount && (
                <span className="hf">额度 <b>{graph.headerFacts.facilityAmount}</b></span>
              )}
              {graph.headerFacts.purpose && (
                <span className="hf">用途 <b>{graph.headerFacts.purpose}</b></span>
              )}
              {graph.headerFacts.rate && (
                <span className="hf">利率 <b>{graph.headerFacts.rate}</b></span>
              )}
              {(graph.headerFacts.termStart || graph.headerFacts.termEnd) && (
                <span className="hf">
                  期限 <b>{graph.headerFacts.termStart ?? '—'} ~ {graph.headerFacts.termEnd ?? '—'}</b>
                </span>
              )}
              <span className="hf">
                提款金额 <b>{detail.drawdown_currency ? `${detail.drawdown_currency} ` : ''}{fmt(detail.drawdown_amount)}</b>
              </span>
              {graph.headerFacts.drawdownDate && (
                <span className="hf">放款日 <b>{graph.headerFacts.drawdownDate}</b></span>
              )}
              {graph.headerFacts.maturityDate && (
                <span className="hf">到期日 <b>{graph.headerFacts.maturityDate}</b></span>
              )}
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
        message={`服务端执行状态：${{ queued: '排队中', running: '处理中', failed: '失败', interrupted: '已中断', completed: '已结束' }[reviewExecution.status]}`}
        description={`${{ parse: '材料解析', submit: '保存解析结果', review: '业务初审', refresh: '更新解析' }[reviewExecution.stage]} · ${reviewExecution.detail || '状态来自服务器队列；现有材料和历史结果仍保留。'}`} />}
      {!reviewVerified && !reviewReadError && <Alert style={{ marginBottom: 12 }} type="warning"
        message="当前材料尚无有效业务审核结论。可查看或下载含未决项的过程报告；最终审批仍须依据有效审核版本。" />}
      <div className="review-workspace">
        <aside className="workspace-materials" aria-label="客户与材料">
          <Card title="材料" size="small" loading={loading}>
            <h3>{detail?.customer_name || detail?.borrower || '客户待核实'}</h3>
            <p className="muted">客户号：{detail?.customer_no || '待关联'}</p>
            <MaterialSidebar documents={detail?.documents ?? []} nodes={graph.nodes} supports={graph.supports}
              selectedId={selectedDocumentId} onSelect={(doc) => {
                setSelectedDocumentId(doc.id)
                // 材料选择只更新当前页面上下文；不要把审核或最终回复强行跳回识别页。
                if (!['parsing-evidence', 'review', 'final'].includes(activeTab)) setActiveTab('parsing-evidence')
              }} />
          </Card>
        </aside>
        <main className="workspace-comparisons" aria-label="材料比对与复核">
          <Card loading={loading}>
            <Tabs activeKey={activeTab} onChange={setActiveTab} items={tabItems} />
          </Card>
        </main>
      </div>

      <PdfSourceViewer visible={pdf.pdfVisible} source={pdf.pdfSource} onClose={pdf.close}
        mode={pdf.pdfMode} documents={pdf.pdfDocuments} onSelectDocument={pdf.selectDocument} />

      {processReportPreview}

      {/* 字段更正弹窗（经办人/审核人皆可） */}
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
