import type { BusinessReviewFinding, BusinessReviewRun, CheckResult, DocumentOut, FieldSource } from '@/types'
import { findingReferencesDocument, highestRisk, riskLabels, riskRank, type RiskLevel } from './reviewRisk'
import { fieldValueText } from '@/parsing/fieldRowsText'
import './PaymentReviewSummary.css'

type ScopedFinding = BusinessReviewFinding & {
  transaction_scope?: { payment_doc_id?: number; document_ids?: number[] }
  document_ids?: number[]
}
interface Props {
  documents: DocumentOut[]
  review: BusinessReviewRun | null
  checks?: CheckResult[]
  onViewDocument?: (docId: number) => void
  onSelectDocument?: (doc: DocumentOut) => void
  onLocateEvidence?: (source: FieldSource) => void
  selectedDocumentId: number | null
  onSelectFinding?: (findingId: string) => void
  onSelectFindings?: (findingIds: string[]) => void
  paymentMaterialIds?: Map<number, number[]>
  onRefresh?: () => void
  refreshing?: boolean
  onExport?: () => void
  exporting?: boolean
  exportDisabled?: boolean
  retrySlotId?: string
}
interface SummaryItem { key: string; title: string; summary?: string; reason: string; actions: string[]; finding_ids: string[]; status: string; risk_level: RiskLevel | null }
interface SummarySection { key: string; items: SummaryItem[]; technical_count: number; message: string; status_counts: Record<string, number> }
interface SummaryProjection { schema: string; sections: SummarySection[] }

function documentFieldValue(document: DocumentOut, key: string): { value: unknown; provided: boolean } {
  const decision = document.field_decisions?.[key]
  if (decision && Object.prototype.hasOwnProperty.call(decision, 'value')) {
    return { value: decision.value, provided: true }
  }
  if (Object.prototype.hasOwnProperty.call(document.fields ?? {}, key)) {
    return { value: document.fields[key], provided: true }
  }
  const parsing = document.fields?._parsing_current ?? document.fields?._parsing
  const parsed = parsing?.fields?.[key]
  if (parsed) {
    const value = Object.prototype.hasOwnProperty.call(parsed, 'final_value') ? parsed.final_value
      : Object.prototype.hasOwnProperty.call(parsed, 'effective_value') ? parsed.effective_value
        : parsed.machine?.effective_value ?? parsed.machine?.value
    return { value, provided: value != null && value !== '' }
  }
  return { value: undefined, provided: false }
}

function documentFieldText(document: DocumentOut, key: string): string {
  const { value, provided } = documentFieldValue(document, key)
  const text = fieldValueText(key, value).trim()
  return text && text !== '未识别' ? text : provided ? '未识别' : '未提供'
}

function paymentDescription(document: DocumentOut | undefined, index: number): string {
  const label = index >= 0 ? `第${index + 1}笔支付指令` : '该支付指令'
  if (!document) return `本板块审核${label}；对应材料未提供，付款人、收款人、金额币种和用途均未提供。具体规则结论、风险与证据见下方。`
  const code = document.doc_code ? `（${document.doc_code}）` : ''
  const amount = documentFieldText(document, 'amount')
  const currency = documentFieldText(document, 'currency')
  const amountText = amount === '未提供' && currency === '未提供' ? '未提供' : `${currency} ${amount}`.trim()
  return `本板块审核${label}${code}，核对付款人、收款人、金额币种、付款日期、用途及其与相关材料的一致性。当前材料信息：付款人 ${documentFieldText(document, 'remitter_name')}；收款人 ${documentFieldText(document, 'payee')}；金额/币种 ${amountText}；用途 ${documentFieldText(document, 'purpose')}。具体规则结论、风险与证据见下方。`
}

function sectionDescription(sectionKey: string, payment: DocumentOut | undefined, paymentIndex: number): string {
  if (sectionKey.startsWith('payment:')) return paymentDescription(payment, paymentIndex)
  if (sectionKey === 'compliance') {
    return '本板块审核全案合规与制裁相关规则，结合当前任务材料和适用依据核对。具体法规结论、风险与证据见下方。'
  }
  return '本板块审核提款指令与全案材料，关注金额、币种、用途、条款以及与支付指令和支持性材料的关系。具体规则结论、风险与证据见下方。'
}

/** Presentation only: explicit instance identity first; ambiguous legacy items remain case-wide. */
export function partitionReview(findings: BusinessReviewFinding[], documents: DocumentOut[]) {
  const payments = documents.filter(doc => doc.type_code === 'PAYMENT_INSTRUCTION')
  const byPayment = new Map(payments.map(doc => [doc.id, [] as BusinessReviewFinding[]]))
  const general: BusinessReviewFinding[] = [], compliance: BusinessReviewFinding[] = []
  for (const finding of findings) {
    if (finding.dimension === 'E') { compliance.push(finding); continue }
    const scoped = (finding as ScopedFinding).transaction_scope?.payment_doc_id
    if (scoped != null) {
      const rows = byPayment.get(scoped)
      if (rows) { rows.push(finding); continue }
      general.push(finding); continue
    }
    const matches = payments.filter(doc => findingReferencesDocument(finding, doc.id))
    if (matches.length === 1) byPayment.get(matches[0].id)!.push(finding)
    else general.push(finding)
  }
  return { byPayment, general, compliance }
}

export default function PaymentReviewSummary({ documents, review, selectedDocumentId, onSelectFinding, onSelectFindings, paymentMaterialIds, onRefresh, refreshing, onExport, exporting, exportDisabled, retrySlotId }: Props) {
  const findings = review?.findings ?? []
  const projection = review?.review_summary as SummaryProjection | undefined
  const { byPayment } = partitionReview(findings, documents)
  const selected = documents.find(doc => doc.id === selectedDocumentId)
  const payments = documents.filter(doc => doc.type_code === 'PAYMENT_INSTRUCTION')
  const visiblePaymentIds = new Set((selected == null || ['DRAWDOWN_INSTRUCTION', 'FACILITY_LETTER'].includes(selected.type_code)
    ? payments : payments.filter(doc => doc.id === selected.id || paymentMaterialIds?.get(doc.id)?.includes(selected.id) || (byPayment.get(doc.id) ?? []).some(finding =>
      (finding as ScopedFinding).document_ids?.includes(selected.id)
      || (finding as ScopedFinding).transaction_scope?.document_ids?.includes(selected.id)
      || findingReferencesDocument(finding, selected.id)))).map(doc => doc.id))
  const sections = (projection?.sections ?? []).filter(section => !section.key.startsWith('payment:') || visiblePaymentIds.has(Number(section.key.split(':')[1])))
  const incomplete = sections.reduce((count, section) => count + (section.technical_count ?? 0), 0)
  const groups = sections.map(section => {
    const paymentId = section.key.startsWith('payment:') ? Number(section.key.split(':')[1]) : null
    const paymentIndex = paymentId != null ? payments.findIndex(doc => doc.id === paymentId) : -1
    const scope = paymentId != null ? paymentIndex >= 0 ? `第${paymentIndex + 1}笔支付` : '支付' : section.key === 'compliance' ? '全案合规' : '提款与全案'
    const payment = paymentIndex >= 0 ? payments[paymentIndex] : undefined
    const ids = [...new Set(section.items.flatMap(item => item.finding_ids))]
    const seen = new Set<string>()
    const points = section.items.map(item => ({ ...item,
      text: (item.summary || item.reason || item.title).trim().replace(/[；;。\s]+$/u, ''),
      risk: review?.is_current ? highestRisk(findings.filter(finding => item.finding_ids.includes(finding.finding_id))) : null,
    })).filter(item => {
      if (!item.text || seen.has(item.text)) return false
      seen.add(item.text)
      return true
    })
      .sort((left, right) => (right.risk ? riskRank[right.risk] : 0) - (left.risk ? riskRank[left.risk] : 0))
    const previewCount = points[0]?.text.length > 180 ? 1 : Math.min(2, points.length)
    const visiblePoints = review?.is_current ? points.filter(point => point.risk !== 'low') : points
    const foldedPoints = review?.is_current ? points.filter(point => point.risk === 'low') : []
    return { key: section.key, scope, description: sectionDescription(section.key, payment, paymentIndex), ids, points, previewCount, visiblePoints, foldedPoints,
      risk: review?.is_current ? highestRisk(findings.filter(finding => ids.includes(finding.finding_id))) : null }
  }).filter(group => group.points.length)
  const navigate = (ids: string[]) => onSelectFindings ? onSelectFindings(ids) : onSelectFinding?.(ids[0])
  return <section className="prs prs-compact" aria-label="审核要点">
    <div className="prs-primary-actions">
      <button type="button" className="prs-primary-btn" onClick={() => navigate([])}>深度思考</button>
      {onExport && <button type="button" className="prs-primary-btn prs-primary-btn-ghost" disabled={exporting || exportDisabled}
        onClick={onExport}>{exporting ? '导出中…' : '导出明细'}</button>}
    </div>
    <header className="workbench-section-heading prs-points-heading">
      <h3>审核要点</h3>
      <span className="prs-points-tools">
        {retrySlotId && <span id={retrySlotId} className="prs-retry-slot" />}
        {onRefresh && <button type="button" className="prs-more" disabled={refreshing} onClick={onRefresh}
          title="只读取最新结果，不重新审核">{refreshing ? '读取中…' : '刷新'}</button>}
      </span>
    </header>
    {!review || !findings.length ? <p className="prs-empty">尚无审核结果。</p> : <>
      {!review.is_current && <p className="prs-version" role="status">以下为上次审核结果{review.run_id != null ? `（批次 ${review.run_id}）` : ''}，材料或关联已变化，不能作为当前结论。</p>}
      <ol className="prs-brief-list">{groups.map(group => <li key={group.key}>
        <button type="button" className="prs-brief-link" onClick={() => navigate(group.ids)}>
          <span className="prs-group-heading"><strong>{group.scope}</strong><span className="prs-brief-scope">{group.ids.length}项明细</span>
            {group.risk && <span className={`prs-risk prs-risk-${group.risk}`}>{riskLabels[group.risk]}</span>}</span>
          <span className="prs-group-description">{group.description}</span>
          <span className="prs-brief-scope">查看本组明细</span><span className="prs-brief-arrow" aria-hidden="true">›</span>
        </button>
        {group.visiblePoints.map(point => <button key={point.key} type="button" className="prs-brief-link prs-summary-point"
          onClick={() => navigate(point.finding_ids)}>
          {point.risk && <span className={`prs-risk prs-risk-${point.risk}`}>{riskLabels[point.risk]}</span>}
          <span className="prs-brief-text">{point.text}</span><span className="prs-brief-arrow" aria-hidden="true">›</span>
        </button>)}
        {group.foldedPoints.length > 0 &&
          <details className="prs-other-points"><summary>{`低风险其他项 ${group.foldedPoints.length} 项`}</summary>
            {group.foldedPoints.map(point =>
              <button key={point.key} type="button" className="prs-brief-link" onClick={() => navigate(point.finding_ids)}>
                <span className="prs-risk prs-risk-low">{riskLabels.low}</span>
                <span className="prs-brief-text">{point.text}</span><span className="prs-brief-arrow" aria-hidden="true">›</span>
              </button>)}
          </details>}
        {(group.points.length > group.previewCount || group.points.some(point => point.text.length > 180)) &&
          <details className="prs-other-points"><summary>{group.points.some(point => point.text.length > 180)
            ? `完整审核要点 ${group.points.length} 项` : `其余审核要点 ${group.points.length - group.previewCount} 项`}</summary>
            {group.points.slice(group.points.some(point => point.text.length > 180) ? 0 : group.previewCount).map(point =>
              <button key={point.key} type="button" className="prs-brief-link" onClick={() => navigate(point.finding_ids)}>
                <span className="prs-brief-text">{point.text}</span><span className="prs-brief-arrow" aria-hidden="true">›</span>
              </button>)}
          </details>}
      </li>)}</ol>
      {incomplete > 0 && <p className="prs-version" role="status">部分检查尚未完成，已有结果及执行说明见审核明细。</p>}
      {!groups.length && !incomplete && <p className="prs-empty">{projection ? '当前范围未列出业务异常，完整检查及执行状态见下方明细。' : '业务摘要尚未返回，已有结果见下方明细。'}</p>}
    </>}
  </section>
}
