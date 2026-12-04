import type { BusinessReviewFinding } from '@/types'

/** Only the revision saved with this finding describes the rule actually used. */
export default function SavedRuleBasis({ finding }: { finding: BusinessReviewFinding }) {
  const revision = finding.rule_revision
  const mapping = revision?.source_mapping
  const source = mapping && typeof mapping === 'object' && !Array.isArray(mapping)
    ? mapping as Record<string, unknown> : {}
  const sourceLabel = [source.source_file, source.source_sheet, source.source_row]
    .filter(value => typeof value === 'string' || typeof value === 'number').join(' · ')
  return <details className="review-rule-basis">
    <summary>适用规则</summary>
    {revision ? <div>
      <strong>{revision.rule_id} · 版本 {revision.version}</strong>
      <p style={{ whiteSpace: 'pre-wrap' }}>{revision.description || '本版本未保存规则正文。'}</p>
      {revision.ai_prompt && <p style={{ whiteSpace: 'pre-wrap' }}>AI检查提示：{revision.ai_prompt}</p>}
      <p>规则来源：{sourceLabel || '本次快照未记录来源。'}</p>
    </div> : <div>
      <strong>{finding.rule_id}</strong>
      <p>本项未保存规则版本正文，不能以当前规则代替本次审核依据。</p>
    </div>}
  </details>
}
