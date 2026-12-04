import type { BusinessReviewFinding, BusinessReviewRun, CheckResult, DocumentOut, FieldSource } from '@/types'
import { useRef } from 'react'
import { fieldValueText, moneyText } from '@/parsing/fieldRowsText'
import { findingReferencesDocument, highestRisk, riskLabels, riskRank, type RiskLevel } from './reviewRisk'
import { typeLabel } from '@/utils'
import './PaymentReviewSummary.css'

type ScopedFinding = BusinessReviewFinding & {
  transaction_scope?: { payment_doc_id?: number; document_ids?: number[] }
  document_ids?: number[]
}
interface Props {
  summaryBusinessKind?: 'loan' | 'guarantee'
  documentTypes?: SummaryDocumentType[]
  taskCode?: string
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
interface SummaryItem { key: string; title: string; summary?: string; reason: string; actions: string[]; finding_ids: string[]; affected_checks?: { finding_id: string; name: string }[]; status: string; risk_level: RiskLevel | null }
interface SummarySection { key: string; items: SummaryItem[]; technical_count: number; message: string; status_counts: Record<string, number> }
interface SummaryProjection { schema: string; sections: SummarySection[] }
export interface SummaryDocumentType { code: string; label: string; fields?: Array<{ key: string; label: string }> }
type DisplaySection = SummarySection & { scope?: string; description?: string }

/** Render catalog identifiers as labels; the saved model text remains untouched. */
export function summaryDisplayText(text: string, documentTypes: SummaryDocumentType[], findings: BusinessReviewFinding[]) {
  const labels = new Map<string, string>()
  const candidates = new Map<string, Set<string>>()
  const add = (key: string, label: string) => {
    if (!key || !label) return
    const values = candidates.get(key) ?? new Set<string>(); values.add(label); candidates.set(key, values)
  }
  for (const type of documentTypes) {
    add(type.code, type.label)
    for (const field of type.fields ?? []) { add(field.key, field.label); add(`${type.code}.${field.key}`, field.label) }
  }
  // A rule and a field can share an identifier; explicit business field labels
  // describe model prose more accurately than the encompassing check's title.
  for (const finding of findings) if (!candidates.has(finding.rule_id)) add(finding.rule_id, finding.rule_name)
  for (const [key, values] of candidates) if (values.size === 1) labels.set(key, [...values][0])
  return text.replace(/[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)?/g, token => labels.get(token) ?? token)
}

/** Assign whole stored summary items, never duplicate or regenerate their text. */
export function summaryBySubject(sections: SummarySection[], findings: BusinessReviewFinding[], selectedDocumentId: number | null): DisplaySection[] {
  const byId = new Map(findings.map(finding => [finding.finding_id, finding]))
  const groups = new Map<string, DisplaySection>()
  for (const section of sections) for (const item of section.items) {
    const related = item.finding_ids.map(id => byId.get(id))
    if (selectedDocumentId != null && !related.some(finding => finding && findingReferencesDocument(finding, selectedDocumentId))) continue
    const identities = related.map(finding => finding?.subject_id || finding?.subject_scope?.id)
    const unique = new Set(identities)
    const subjectId = identities.length > 0 && unique.size === 1 && identities[0] ? identities[0] : null
    const key = subjectId ? `subject:${subjectId}` : 'case'
    const first = related[0]
    const scope = subjectId ? first?.subject_label || first?.subject_scope?.name || first?.subject_scope?.label || '担保主体' : '全案审核'
    const group = groups.get(key) ?? { ...section, key, scope,
      description: subjectId ? '本担保主体的审核要点；共享材料仍按本次实际依据核对。' : '涉及多个主体或未明确主体的全案审核要点。',
      items: [], technical_count: 0 }
    group.items.push(item); groups.set(key, group)
  }
  return [...groups.values()]
}

function fieldText(document: DocumentOut, key: string): string {
  const decision = document.field_decisions?.[key]
  const hasDecision = decision && Object.prototype.hasOwnProperty.call(decision, 'value')
  const fields = document.fields ?? {}
  const hasField = Object.prototype.hasOwnProperty.call(fields, key)
  const parsed = (fields._parsing_current ?? fields._parsing)?.fields?.[key]
  const parsedValue = parsed && Object.prototype.hasOwnProperty.call(parsed, 'final_value') ? parsed.final_value
    : parsed && Object.prototype.hasOwnProperty.call(parsed, 'effective_value') ? parsed.effective_value
      : parsed?.machine?.effective_value ?? parsed?.machine?.value
  const value = hasDecision ? decision.value : hasField ? fields[key]
    : parsedValue
  const text = key === 'amount' && value != null && value !== '' ? moneyText(value) : fieldValueText(key, value)
  return text.trim().replace(/\s+/g, ' ').replace(/^未识别$/, '')
}

function brief(text: string): string { return text.length > 100 ? `${text.slice(0, 100)}…` : text }

function paymentDescription(document: DocumentOut, index: number): string {
  const fact = (key: string, fallback: string) => fieldText(document, key) || fallback
  const payer = fact('remitter_name', '付款人未识别')
  const payee = fact('payee', '收款人未识别')
  const amount = fact('amount', '金额未识别')
  const currency = fact('currency', '币种未识别')
  const purpose = fieldText(document, 'purpose')
  return `第${index + 1}笔支付：${payer} → ${payee}，${currency} ${amount}${purpose ? `，用途：${brief(purpose)}` : '，用途未提供'}。`
}

function drawdownDescription(documents: DocumentOut[]): string {
  const drawdowns = documents.filter(doc => doc.type_code === 'DRAWDOWN_INSTRUCTION')
  if (!drawdowns.length) return '提款金额、币种及用途未提供。'
  return drawdowns.map((doc, index) => {
    const fact = (key: string, fallback: string) => fieldText(doc, key) || fallback
    const borrower = fieldText(doc, 'borrower_name') || fieldText(doc, 'borrower') || '借款人未识别'
    return `${drawdowns.length > 1 ? `第${index + 1}笔提款` : '本次提款'}：${borrower}，${fact('currency', '币种未识别')} ${fact('amount', '金额未识别')}，${fieldText(doc, 'purpose') ? `用途：${brief(fieldText(doc, 'purpose'))}` : '用途未提供'}。`
  }).join('')
}

function selectedMaterialDescription(document: DocumentOut | undefined): string {
  if (!document) return ''
  const amount = fieldText(document, 'amount')
  const subject = fieldText(document, 'borrower_name') || fieldText(document, 'borrower') || fieldText(document, 'seller') || fieldText(document, 'buyer')
  const facts = [subject, fieldText(document, 'goods_or_service'), fieldText(document, 'purpose'), amount ? `${fieldText(document, 'currency') || '币种未识别'} ${amount}` : ''].filter(Boolean)
  const detail = facts.length ? `：${facts.map(brief).join('；')}` : '，未识别到可展示的关键字段'
  return `当前材料：${typeLabel(document.type_code)}${document.doc_code ? `（${document.doc_code}）` : ''}${detail}。`
}

function sectionDescription(sectionKey: string, payment: DocumentOut | undefined, paymentIndex: number, documents: DocumentOut[]): string {
  if (sectionKey.startsWith('payment:') && payment) return paymentDescription(payment, paymentIndex)
  const drawdown = drawdownDescription(documents)
  if (sectionKey === 'compliance') {
    const payments = documents.filter(doc => doc.type_code === 'PAYMENT_INSTRUCTION')
    const amounts = documents.filter(doc => doc.type_code === 'DRAWDOWN_INSTRUCTION')
      .map(doc => `${fieldText(doc, 'currency') || '币种未识别'} ${fieldText(doc, 'amount') || '金额未识别'}`)
    const payees = [...new Set(payments.map(doc => fieldText(doc, 'payee') || '收款人未识别'))]
    return `${amounts.length ? `本案提款为${amounts.join('、')}` : '本案提款信息未提供'}，${payments.length ? `涉及${payments.length}笔支付，收款方为${payees.join('、')}` : '支付指令未提供'}。`
  }
  return `${drawdown}结合全案材料核对提款条款及支持材料。`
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

export default function PaymentReviewSummary({ taskCode, documents, review, selectedDocumentId, onSelectFinding, onSelectFindings, paymentMaterialIds, onRefresh, refreshing, onExport, exporting, exportDisabled, retrySlotId, summaryBusinessKind = 'loan', documentTypes = [] }: Props) {
  const identity = taskCode ?? documents.map(doc => doc.id).join(',')
  const readingOrder = useRef({ identity, sections: new Map<string, Map<string, { rank: number; initiallyFolded: boolean }>>() })
  if (readingOrder.current.identity !== identity) readingOrder.current = { identity, sections: new Map() }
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
  const originalSections = (projection?.sections ?? []).filter(section => !section.key.startsWith('payment:') || visiblePaymentIds.has(Number(section.key.split(':')[1])))
  const sections: DisplaySection[] = summaryBusinessKind === 'guarantee' ? summaryBySubject(originalSections, findings, selectedDocumentId) : originalSections
  const incomplete = originalSections.reduce((count, section) => count + (section.technical_count ?? 0), 0)
  const display = (text: string) => summaryDisplayText(text, documentTypes, findings)
  const groups = sections.map(section => {
    const paymentId = section.key.startsWith('payment:') ? Number(section.key.split(':')[1]) : null
    const paymentIndex = paymentId != null ? payments.findIndex(doc => doc.id === paymentId) : -1
    const scope = section.scope ?? (paymentId != null ? paymentIndex >= 0 ? `第${paymentIndex + 1}笔支付` : '支付' : section.key === 'compliance' ? '全案合规' : '提款与全案')
    const ids = [...new Set(section.items.flatMap(item => item.finding_ids))]
    const points = section.items.map(item => ({ ...item,
      text: display((item.summary || item.reason || item.title).trim().replace(/[；;。\s]+$/u, '')),
      affectedChecks: [...new Set(item.finding_ids)].map(id => ({ finding_id: id,
        name: item.affected_checks?.find(check => check.finding_id === id)?.name
          || findings.find(finding => finding.finding_id === id)?.rule_name || id })),
      risk: review?.is_current ? highestRisk(findings.filter(finding => item.finding_ids.includes(finding.finding_id))) : null,
    })).filter(item => item.text)
      .sort((left, right) => (right.risk ? riskRank[right.risk] : 0) - (left.risk ? riskRank[left.risk] : 0))
    let order = readingOrder.current.sections.get(section.key)
    if (!order) { order = new Map(); readingOrder.current.sections.set(section.key, order) }
    // Rank the first view by risk, then keep existing cards in their reading positions.
    // Newly discovered cards append; a resolved card stays visible for the reader.
    for (const point of points) if (!order.has(point.key)) order.set(point.key, {
      rank: order.size, initiallyFolded: Boolean(review?.is_current && point.risk === 'low'),
    })
    points.sort((left, right) => order!.get(left.key)!.rank - order!.get(right.key)!.rank)
    const folded = (point: typeof points[number]) => review?.is_current && point.risk === 'low' && order!.get(point.key)!.initiallyFolded
    const visiblePoints = points.filter(point => !folded(point))
    const foldedPoints = points.filter(folded)
    return { key: section.key, scope, description: section.description ?? sectionDescription(section.key, payments[paymentIndex], paymentIndex, documents), ids, points, visiblePoints, foldedPoints,
      risk: review?.is_current ? highestRisk(findings.filter(finding => ids.includes(finding.finding_id))) : null }
  }).filter(group => group.points.length)
  const navigate = (ids: string[]) => onSelectFindings ? onSelectFindings(ids) : onSelectFinding?.(ids[0])
  const renderPoint = (point: typeof groups[number]['points'][number]) => <div key={point.key} className="prs-issue-card">
    <button type="button" className={`prs-brief-link${point.risk !== 'low' ? ' prs-summary-point' : ''}`} onClick={() => navigate(point.finding_ids)}>
      {point.risk && <span className={`prs-risk prs-risk-${point.risk}`}>{riskLabels[point.risk]}</span>}
      <span className="prs-brief-text">{point.text}</span><span className="prs-brief-arrow" aria-hidden="true">›</span>
    </button>
    {point.affectedChecks.length > 1 && <p className="prs-affected-checks">
      影响 {point.affectedChecks.length} 项检查：{point.affectedChecks.map((check, index) =>
        <span key={check.finding_id}>{index > 0 && '、'}<button type="button" className="prs-more"
          onClick={() => navigate([check.finding_id])}>{display(check.name)}</button></span>)}
    </p>}
  </div>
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
    {summaryBusinessKind !== 'guarantee' && selected && !['PAYMENT_INSTRUCTION', 'DRAWDOWN_INSTRUCTION'].includes(selected.type_code) &&
      <p className="prs-group-description">{selectedMaterialDescription(selected)}</p>}
    {!review || !findings.length ? <p className="prs-empty">{refreshing ? '正在读取审核结果…' : '尚无审核结果。'}</p> : <>
      {!review.is_current && <p className="prs-version" role="status">以下为上次审核结果{review.run_id != null ? `（批次 ${review.run_id}）` : ''}，材料或关联已变化，不能作为当前结论。</p>}
      <ol className="prs-brief-list">{groups.map(group => <li key={group.key}>
        <button type="button" className="prs-brief-link" onClick={() => navigate(group.ids)}>
          <span className="prs-group-heading"><strong>{group.scope}</strong><span className="prs-brief-scope">{group.ids.length}项明细</span>
            {group.risk && <span className={`prs-risk prs-risk-${group.risk}`}>{riskLabels[group.risk]}</span>}</span>
          <span className="prs-group-description">{group.description}</span>
          <span className="prs-brief-scope">查看本组明细</span><span className="prs-brief-arrow" aria-hidden="true">›</span>
        </button>
        {group.visiblePoints.map(renderPoint)}
        {group.foldedPoints.length > 0 &&
          <details className="prs-other-points"><summary>{`低风险其他项 ${group.foldedPoints.length} 项`}</summary>
            {group.foldedPoints.map(renderPoint)}
          </details>}
      </li>)}</ol>
      {incomplete > 0 && <p className="prs-version" role="status">部分检查尚未完成，已有结果及执行说明见审核明细。</p>}
      {!groups.length && !incomplete && <p className="prs-empty">{projection ? '当前范围未列出业务异常，完整检查及执行状态见下方明细。' : '业务摘要尚未返回，已有结果见下方明细。'}</p>}
    </>}
  </section>
}
