import { Alert, Button, Empty, Space } from 'antd'
import type { BusinessReviewFinding, DocumentOut } from '@/types'
import { aiExecutionError, findingNotApplicable, findingReferencesDocument, findingRisk, isParsingDiagnostic, riskLabels, riskRank } from '@/views/task-object/reviewRisk'
import { findingScopeLabel } from '@/views/task-object/reviewEvidence'
import SavedRuleBasis from './SavedRuleBasis'
import '@/views/task-object/PaymentReviewSummary.css'
import './GuaranteeReviewSummary.css'

export default function GuaranteeReviewSummary({ findings, current, selectedId, documents, onFinding, onDetails }: {
  findings: BusinessReviewFinding[]; current: boolean; selectedId: number | null; documents: DocumentOut[]
  onFinding: (finding: BusinessReviewFinding) => void; onDetails: () => void
}) {
  const visible = findings.filter(item => !isParsingDiagnostic(item) && (selectedId == null || findingReferencesDocument(item, selectedId)))
  const groups = new Map<string, { label: string; findings: BusinessReviewFinding[] }>()
  for (const finding of visible) {
    // Missing legacy identities stay case-wide; names and rule IDs are not identity.
    const key = finding.subject_id || finding.subject_scope?.id || 'case'
    const group = groups.get(key) ?? { label: key === 'case' ? '全案审核（主体标识未记录）' : findingScopeLabel(finding) || '担保主体', findings: [] }
    group.findings.push(finding)
    groups.set(key, group)
  }
  const renderFinding = (finding: BusinessReviewFinding) => {
    const risk = findingRisk(finding)
    return <article className="prs-issue-card guarantee-summary-item" key={finding.finding_id} data-finding-id={finding.finding_id}>
      <div className="guarantee-summary-item-head">
        <span className={`prs-risk prs-risk-${risk ?? 'unrated'}`}>{risk ? riskLabels[risk] : findingNotApplicable(finding) ? '不适用' : aiExecutionError(finding) ? '执行未完成' : '风险未评定'}</span>
        <strong>{finding.rule_name}</strong>
        <Button size="small" aria-label={finding.rule_name} onClick={() => onFinding(finding)}>查看明细</Button>
      </div>
      <p className="guarantee-summary-conclusion">{finding.reason || finding.why || '本项未保存具体结论，请查看执行情况。'}</p>
      <SavedRuleBasis finding={finding} />
    </article>
  }
  return <section className="prs prs-compact guarantee-review-summary" aria-label="担保审核概览">
    <Space className="workbench-section-heading"><strong>担保审核概览</strong><Button size="small" onClick={onDetails}>查看审核明细</Button></Space>
    <p className="prs-group-description">本案 {documents.length} 份材料；按担保主体查看审核要点与依据。</p>
    {!current && <Alert type="info" showIcon message="尚无本轮有效审核结果，请查看处理进度。" />}
    {current && !visible.length && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前范围没有审核项" />}
    {current && [...groups.entries()].map(([key, group]) => {
      const rank = (item: BusinessReviewFinding) => { const risk = findingRisk(item); return risk ? riskRank[risk] : 0 }
      const ordered = [...group.findings].sort((left, right) => rank(right) - rank(left))
      const priority = ordered.filter(item => ['high', 'medium'].includes(findingRisk(item) ?? '') || !!aiExecutionError(item))
      const low = ordered.filter(item => findingRisk(item) === 'low')
      const other = ordered.filter(item => !priority.includes(item) && !low.includes(item))
      return <section key={key} className="guarantee-summary-subject" aria-label={`${group.label}审核要点`}>
        <h3>{group.label}<span>{group.findings.length} 项审核</span></h3>
        {priority.map(renderFinding)}
        {low.length > 0 && <details className="prs-other-points"><summary>低风险 {low.length} 项</summary>{low.map(renderFinding)}</details>}
        {other.length > 0 && <details className="prs-other-points"><summary>不适用及风险未评定 {other.length} 项</summary>{other.map(renderFinding)}</details>}
      </section>
    })}
  </section>
}
