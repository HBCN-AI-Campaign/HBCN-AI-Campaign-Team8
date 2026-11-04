import { useState } from 'react'
import type { BusinessReviewFinding, BusinessReviewRun, CheckResult, DocumentOut, FieldSource } from '@/types'
import { findingReferencesDocument, aiExecutionError, findingRisk, riskLabels, type RiskLevel } from './reviewRisk'
import { reviewEvidenceRows, validReviewLocation } from './reviewEvidence'
import './PaymentReviewSummary.css'

type ScopedFinding = BusinessReviewFinding & {
  transaction_scope?: { payment_doc_id?: number; document_ids?: number[] }
  document_ids?: number[]
}
interface Props {
  documents: DocumentOut[]
  review: BusinessReviewRun | null
  checks: CheckResult[]
  selectedDocumentId: number | null
  onViewDocument: (docId: number) => void
  onSelectDocument: (document: DocumentOut) => void
  onLocateEvidence?: (source: FieldSource) => void
  onSelectFinding?: (findingId: string) => void
}
const statusNames: Record<string, string> = { pass: '通过', fail: '不一致', needs_review: '待核实', not_applicable: '不适用' }
function reminders(finding: BusinessReviewFinding): string[] {
  return (Array.isArray(finding.reminder) ? finding.reminder : [finding.reminder])
    .filter((value): value is string => typeof value === 'string' && Boolean(value.trim()))
}
interface SummaryItem { key: string; title: string; reason: string; actions: string[]; finding_ids: string[]; status: string; risk_level: RiskLevel | null }
interface SummarySection { key: string; items: SummaryItem[]; technical_count: number; message: string; status_counts: Record<string, number> }
interface SummaryProjection { schema: string; sections: SummarySection[] }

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

export default function PaymentReviewSummary({ documents, review, checks, selectedDocumentId,
  onViewDocument, onSelectDocument, onLocateEvidence, onSelectFinding }: Props) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({})
  const findings = review?.findings ?? []
  const projection = (review as (BusinessReviewRun & { review_summary?: SummaryProjection }) | null)?.review_summary
  const { byPayment, general, compliance } = partitionReview(findings, documents)
  const payments = documents.filter(doc => doc.type_code === 'PAYMENT_INSTRUCTION')
  const selected = documents.find(doc => doc.id === selectedDocumentId)
  // A supporting document may belong to several payments; show each actual matching context.
  const visiblePayments = selected == null || ['DRAWDOWN_INSTRUCTION', 'FACILITY_LETTER'].includes(selected.type_code)
    ? payments : payments.filter(doc => doc.id === selected.id || (byPayment.get(doc.id) ?? []).some(finding =>
      (finding as ScopedFinding).document_ids?.includes(selected.id)
      || (finding as ScopedFinding).transaction_scope?.document_ids?.includes(selected.id)
      || findingReferencesDocument(finding, selected.id)))

  function findingDetail(finding: BusinessReviewFinding, index: number) {
    const rows = reviewEvidenceRows(finding.evidence_refs?.length ? finding.evidence_refs : finding.evidence, documents)
    const relatedChecks = checks.filter(check => check.rule_id === finding.rule_id)
    // Legacy checks have no instance ID: don't attach a possibly different payment's comparison.
    const check = relatedChecks.length === 1 && findings.filter(row => row.rule_id === finding.rule_id).length === 1
      ? relatedChecks[0] : null
    const risk = findingRisk(finding)
    const diagnostics = finding.c1_review?.analysis_diagnostics ?? []
    const storedStatus = (finding as BusinessReviewFinding & { stored_status?: string }).stored_status
    return <details className="prs-finding" key={`${finding.finding_id}-${index}`}>
      <summary><span className={`prs-status prs-status-${finding.status}`}>{statusNames[finding.status] ?? '状态未知'}</span>
        <span>{finding.rule_name || finding.rule_id || '未命名检查'}</span>
        {risk && <span className={`prs-risk prs-risk-${risk}`}>{riskLabels[risk]}</span>}
        {finding.resolution && <span className="prs-muted">已登记处置</span>}</summary>
      <div className="prs-finding-body">
        {(finding as ScopedFinding).transaction_scope?.payment_doc_id != null && <p className="prs-muted">支付上下文：{documents.find(doc => doc.id === (finding as ScopedFinding).transaction_scope?.payment_doc_id)?.doc_code ?? '原支付材料已不可用'}</p>}
        <p>{finding.reason || finding.why || '本项尚未提供判断说明。'}</p>
        {storedStatus && <p className="prs-muted">显示已保存的模型初判；历史记录为{statusNames[storedStatus] ?? storedStatus}，引用定位问题单独保留。</p>}
        {!!diagnostics.length && <details className="prs-diagnostics"><summary>执行与引用说明 · {diagnostics.length} 项</summary>
          {diagnostics.map((item, i) => <p key={i}>{item.message}</p>)}
        </details>}
        {aiExecutionError(finding) && <p>本项执行未完成，技术失败不代表材料缺失或不通过。</p>}
        {reminders(finding).map((text, i) => <p key={i}>提醒：{text}</p>)}
        {finding.suggestion && <p>原规则建议：{finding.suggestion}</p>}
        {finding.completion_blocked_reason && <p>{finding.completion_blocked_reason}</p>}
        {finding.resolution && <p>处置记录：{finding.resolution.actor_name} · {finding.resolution.reason || '未填写理由'} · {finding.resolution.recorded_at}</p>}
        {check && <details><summary>比较字段与适用规则</summary>
          {check.rule_text && <p>{check.rule_text}</p>}
          {reviewEvidenceRows(check.detail, documents).map((row, i) => <p key={i}>{row.text}</p>)}
        </details>}
        {finding.related_fields?.length ? <div className="prs-links">关联字段：{finding.related_fields.map((ref, i) => {
          const doc = documents.find(item => item.id === ref.doc_id)
          return <button type="button" key={i} disabled={!doc} onClick={() => doc && onSelectDocument(doc)}>
            {doc?.doc_code ?? `材料 ${ref.doc_id}`} · {ref.field_key}</button>
        })}</div> : null}
        <details><summary>材料证据（{rows.length}）</summary>
          {!rows.length && <p className="prs-muted">本项未提供证据引用，无法定位。</p>}
          {rows.map((row, i) => <div className="prs-evidence" key={i}>
            <p>{row.text}</p>
            <span className="prs-muted">{validReviewLocation(row.source) ? `第 ${row.source!.page} 页` : '无法框定位'}</span>
            {row.source?.pdf_file && <button type="button" onClick={() => {
              if (onLocateEvidence) onLocateEvidence(row.source!)
              else { const doc = documents.find(item => item.doc_code === row.source?.doc_code); if (doc) onViewDocument(doc.id) }
            }}>{onLocateEvidence && validReviewLocation(row.source) ? '定位原文' : '查看原件'}</button>}
          </div>)}
        </details>
        {onSelectFinding && <button type="button" className="prs-action" onClick={() => onSelectFinding(finding.finding_id)}>查看完整比对与处置</button>}
      </div>
    </details>
  }
  function section(title: string, rows: BusinessReviewFinding[], payment?: DocumentOut) {
    const key = payment ? `payment:${payment.id}` : title === '合规分析' ? 'compliance' : 'general'
    const summary = projection?.sections.find(item => item.key === key)
    const notices = summary?.items ?? []
    const remaining = Math.max(0, notices.length - 3)
    const sectionKey = `${review?.run_id ?? 'none'}:${review?.input_hash ?? ''}:${payment?.id ?? title}`
    return <article className="prs-card" key={payment?.id ?? title}>
      <header><h3>{title}</h3><span className="prs-muted">{rows.length} 项检查</span>
        {payment && <button type="button" disabled={!payment.pdf_file} onClick={() => onViewDocument(payment.id)}>查看支付原件</button>}</header>
      {!!notices.length && <ol className="prs-notices">{(expanded[sectionKey] ? notices : notices.slice(0, 3)).map(item => <li key={item.key}>
        <div className="prs-notice-heading">{item.risk_level && <span className={`prs-risk prs-risk-${item.risk_level}`}>{riskLabels[item.risk_level]}</span>}
          <span className={`prs-status prs-status-${item.status}`}>{statusNames[item.status] ?? '待核实'}</span><strong>{item.title}</strong>
        </div><p>{item.reason}</p>
        {!!item.actions.length && <p className="prs-next-step">需处理：{item.actions.join('；')}</p>}
      </li>)}</ol>}
      {!notices.length && <p className="prs-comment">{summary?.message ?? (!rows.length ? '暂无对应审核结果。' : '业务摘要尚未返回，可展开查看已有规则结果。')}</p>}
      {!!summary?.technical_count && !!notices.length && <p className="prs-muted">另有 {summary.technical_count} 项执行或结果格式待补全，可在详情查看。</p>}
      {remaining > 0 && <button type="button" className="prs-more" onClick={() => setExpanded(value => ({ ...value, [sectionKey]: !value[sectionKey] }))}>
        {expanded[sectionKey] ? '收起更多待办' : `另 ${remaining} 项待办，展开查看`}
      </button>}
      <details className="prs-details"><summary>查看审核详情 · 全部 {rows.length} 项</summary>
        {rows.map(findingDetail)}
      </details>
    </article>
  }
  return <section className="prs" aria-label="本次审核要点">
    <div className="prs-title"><strong>本次审核要点</strong><span className="prs-muted">{review?.run_id ? `审核批次 ${review.run_id}` : '尚无审核批次'}</span></div>
    {!review || !findings.length ? <p className="prs-empty">尚无审核结果。完成审核后，这里显示提款及逐笔支付要点。</p> : <>
      {!review.is_current && <p className="prs-version" role="status">以下为上次审核结果，材料或关联已变化，不能作为当前结论。</p>}
      {section('提款、授信与全案检查', general)}
      {visiblePayments.map(doc => section(`本笔审核要点 · ${doc.doc_code}`, byPayment.get(doc.id) ?? [], doc))}
      {!visiblePayments.length && <p className="prs-empty">{payments.length ? '当前材料尚无明确的支付审核归属；全案检查与字段追溯仍可查看。' : '暂无支付指令材料。'}</p>}
      {section('合规分析', compliance)}
    </>}
  </section>
}
