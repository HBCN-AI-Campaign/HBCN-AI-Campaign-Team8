import type { BusinessReviewFinding } from '@/types'

type RecordValue = Record<string, unknown>
const record = (value: unknown): RecordValue => value && typeof value === 'object' && !Array.isArray(value) ? value as RecordValue : {}
const text = (value: unknown): string => typeof value === 'string' ? value.trim() : typeof value === 'number' ? String(value) : ''
const sourceStates: Record<string, string> = { candidate: '候选来源', draft: '草稿', approved: '记录为已批准', rejected: '记录为未获批准', pending: '待审核', confirmed: '记录为已确认' }

// Older snapshots embed a JSON execution definition between ordinary prompt paragraphs.
function splitExecutionDefinition(prompt: string) {
  const marker = '执行定义与适用条件：'
  const markerIndex = prompt.indexOf(marker)
  if (markerIndex < 0) return { prompt, definition: '' }
  const start = prompt.indexOf('{', markerIndex + marker.length)
  if (start < 0 || prompt.slice(markerIndex + marker.length, start).trim()) return { prompt, definition: '' }
  let depth = 0, quoted = false, escaped = false
  for (let i = start; i < prompt.length; i++) {
    const char = prompt[i]
    if (quoted) {
      if (escaped) escaped = false
      else if (char === '\\') escaped = true
      else if (char === '"') quoted = false
    } else if (char === '"') quoted = true
    else if (char === '{') depth++
    else if (char === '}' && --depth === 0) {
      const definition = prompt.slice(start, i + 1)
      try { JSON.parse(definition) } catch { return { prompt, definition: '' } }
      return { prompt: [prompt.slice(0, markerIndex).trim(), prompt.slice(i + 1).trim()].filter(Boolean).join('\n'), definition }
    }
  }
  return { prompt, definition: '' }
}

/** These are declarations in the saved rule, not proof that source text was read. */
export function savedRuleSources(finding: BusinessReviewFinding) {
  const revision = record(finding.rule_revision)
  const mapping = record(revision.source_mapping)
  const definition = record(mapping.source_definition)
  const declarations = [definition.sourceIds, mapping.sourceIds, revision.sourceIds, record(revision.source_rule).sourceIds]
    .flatMap(value => Array.isArray(value) ? value : [])
  const rows = Array.isArray(mapping.mapping_rows) ? mapping.mapping_rows.map(record) : []
  const references = new Map<string, RecordValue>()
  for (const declaration of declarations) {
    const value: RecordValue = typeof declaration === 'string' ? { id: declaration } : record(declaration)
    const id = text(value.id || value.sourceId)
    if (id) references.set(id, { ...references.get(id), ...value })
  }
  rows.forEach((row, index) => {
    const id = text(row.id || row.sourceId)
    // Legacy spreadsheet mapping rows without source metadata are not evidence titles.
    if (!id && !text(row.reference || row.name || row.title || row.label)) return
    references.set(id || `unnumbered:${index}`, { ...references.get(id), ...row })
  })
  return [...references.values()].map(value => ({
    id: text(value.id || value.sourceId), name: text(value.name || value.title || value.label),
    reference: text(value.reference), disposition: text(value.disposition || value.status),
    reason: text(value.reason), approvalRef: text(value.approvalRef || value.approval_ref),
  }))
}

/** Only the revision saved with this finding describes the rule actually used. */
export default function SavedRuleBasis({ finding }: { finding: BusinessReviewFinding }) {
  const revision = finding.rule_revision
  const source = record(revision?.source_mapping)
  const sourceLabel = [source.source_file, source.source_sheet, source.source_row].map(text).filter(Boolean).join(' · ')
  const declarations = savedRuleSources(finding)
  const prompt = splitExecutionDefinition(revision?.ai_prompt || '')
  return <details className="review-rule-basis">
    <summary>适用规则</summary>
    {revision ? <div>
      <p>本次实际采用规则快照</p>
      <strong>{revision.rule_id} · 版本 {revision.version}</strong>
      <p style={{ whiteSpace: 'pre-wrap' }}>{revision.description || '本版本未保存规则正文。'}</p>
      {prompt.prompt && <p style={{ whiteSpace: 'pre-wrap' }}>AI检查提示：{prompt.prompt}</p>}
      {prompt.definition && <details><summary>执行定义（技术详情）</summary><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{prompt.definition}</pre></details>}
      <p>规则配置来源：{sourceLabel || '本次快照未记录。'}</p>
      <section aria-label="规则声明来源">
        <strong>规则声明来源</strong>
        {declarations.length ? <>
          <p>以下为规则保存的来源编号与审核记录，不证明已检索到来源正文；实际检索片段由“本次资料依据”另行展示。</p>
          <ul>{declarations.map((item, index) => <li key={`${item.id}:${index}`}>
            <p>{item.name || '来源名称未记录'} · 编号：{item.id || '未记录'}</p>
            {item.reference && <p>声明位置：{item.reference}</p>}
            <p>来源审核状态：{sourceStates[item.disposition] || '未记录可识别的审核状态'}</p>
            <p>批准凭据：{item.approvalRef || '未记录'}</p>
            {item.reason && <p style={{ whiteSpace: 'pre-wrap' }}>{item.reason}</p>}
          </li>)}</ul>
        </> : <p>本次规则快照未记录声明来源编号或名称。</p>}
      </section>
    </div> : <div>
      <strong>{finding.rule_id}</strong>
      <p>本项未保存规则版本正文，不能以当前规则代替本次审核依据。</p>
    </div>}
  </details>
}
