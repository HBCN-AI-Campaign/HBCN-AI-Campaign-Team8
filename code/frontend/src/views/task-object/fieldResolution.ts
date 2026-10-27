export type FieldResolutionOutcome = 'success' | 'partial_failure' | 'failure'

export interface FieldResolutionSummary {
  outcome: FieldResolutionOutcome
  resolvedCount: number
  errorCount: number
  message: string
  diagnostics: string[]
  traceCount: number
}

function aiResolvedFieldCount(task: unknown, errors: unknown[]): number {
  if (!task || typeof task !== 'object') return 0
  const documents = (task as { documents?: unknown }).documents
  if (!Array.isArray(documents)) return 0
  const resolved = new Set<string>()
  documents.forEach((document, documentIndex) => {
    if (!document || typeof document !== 'object') return
    const record = document as Record<string, unknown>
    const docCode = String(record.doc_code ?? documentIndex)
    const fields = record.fields
    const current = fields && typeof fields === 'object' ? (fields as Record<string, unknown>)._parsing_current : null
    const original = fields && typeof fields === 'object' ? (fields as Record<string, unknown>)._parsing : null
    const sourceCode = String((original as Record<string, unknown> | null)?.source_doc_code ?? docCode)
    const failed = (key: string) => errors.some(error => {
      if (!error || typeof error !== 'object') return false
      const item = error as Record<string, unknown>
      return item.id === `${sourceCode}:${key}` || item.id === `${docCode}:${key}`
        || (item.doc_code === sourceCode && item.code === 'SDK_FIELD_RESOLUTION_UNAVAILABLE')
    })
    const decisions = record.field_decisions
    if (decisions && typeof decisions === 'object' && !Array.isArray(decisions)) {
      Object.entries(decisions as Record<string, unknown>).forEach(([key, value]) => {
        if (!failed(key) && value && typeof value === 'object' && (value as Record<string, unknown>).value_origin === 'ai') {
          resolved.add(`${docCode}:${key}`)
        }
      })
    }
    const currentFields = current && typeof current === 'object' ? (current as Record<string, unknown>).fields : null
    if (currentFields && typeof currentFields === 'object' && !Array.isArray(currentFields)) {
      Object.entries(currentFields as Record<string, unknown>).forEach(([key, value]) => {
        const machine = value && typeof value === 'object' ? (value as Record<string, unknown>).machine : null
        if (!failed(key) && machine && typeof machine === 'object' && (machine as Record<string, unknown>).value_origin === 'ai') {
          resolved.add(`${docCode}:${key}`)
        }
      })
    }
  })
  return resolved.size
}

export function summarizeFieldResolution(response: { field_resolution?: unknown; task?: unknown }): FieldResolutionSummary {
  const raw = response.field_resolution
  const resolution = raw && typeof raw === 'object' ? raw as Record<string, unknown> : {}
  const errors = Array.isArray(resolution.errors) ? resolution.errors : []
  const resolvedCount = aiResolvedFieldCount(response.task, errors)
  const errorCount = errors.length
  const diagnostics = errors.map(error => {
    if (!error || typeof error !== 'object') return String(error)
    const item = error as Record<string, unknown>
    return [item.id ?? item.doc_code ?? '未提供字段定位', item.code ?? '未提供错误码', item.failure_kind, item.exception_type].filter(Boolean).join(' · ')
  })
  const traceCount = Array.isArray(resolution.model_trace) ? resolution.model_trace.length : 0
  const common = { resolvedCount, errorCount, diagnostics, traceCount }
  if (errorCount > 0 && resolvedCount > 0) {
    return { outcome: 'partial_failure', ...common,
      message: `AI 部分处理失败：${resolvedCount} 项保留有效 AI 结果，另有 ${errorCount} 条技术错误；失败字段未完成本次处理，现有结果已保留。` }
  }
  if (errorCount > 0 || resolvedCount === 0 || !Array.isArray(resolution.errors)) {
    return { outcome: 'failure', ...common,
      message: errorCount > 0
        ? `AI 字段补全技术失败：${errorCount} 条错误，未形成可用 AI 字段值；现有结果已保留。`
        : '未收到可确认的 AI 字段处理结果，不能确认补全完成；现有结果已保留。' }
  }
  return { outcome: 'success', ...common,
    message: `AI 字段处理返回无技术错误，${resolvedCount} 项具有 AI 结果；审核结果已刷新。` }
}
