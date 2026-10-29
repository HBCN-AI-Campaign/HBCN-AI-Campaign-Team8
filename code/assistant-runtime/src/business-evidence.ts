/** A lossless model view of the authorized payload. The original stays available
 * through the legacy offset reader; references never cross document boundaries. */
type ObjectValue = Record<string, unknown>
type Context = { doc_code?: string; field_key?: string; label?: string; page?: number }
export type EvidenceEntry = {
  source_ref: string
  doc_code?: string
  page?: number
  evidence: ObjectValue
  contexts: Context[]
  occurrences: number
}
export type PreparedBusinessEvidence = {
  view: ObjectValue
  entries: EvidenceEntry[]
  original_chars: number
  model_chars: number
  referenced_sources: number
}
export type EvidenceQuery = {
  query?: string
  doc_code?: string
  page?: number
  source_ref?: string
  start?: number
}

function object(value: unknown): value is ObjectValue {
  return value !== null && typeof value === "object" && !Array.isArray(value)
}

function contextOf(value: ObjectValue, parent: Context): Context {
  return {
    ...parent,
    ...(typeof value.doc_code === "string" ? { doc_code: value.doc_code }
      : typeof value.source_scope === "string" ? { doc_code: value.source_scope } : {}),
    ...(typeof value.key === "string" ? { field_key: value.key } : {}),
    ...(typeof value.label === "string" ? { label: value.label } : {}),
    ...(typeof value.page === "number" ? { page: value.page } : {}),
  }
}

export function prepareBusinessEvidence(payload: ObjectValue): PreparedBusinessEvidence {
  const entries: EvidenceEntry[] = []
  const bySource = new Map<string, EvidenceEntry>()
  const root: Context = object(payload.source_scope) && typeof payload.source_scope.doc_code === "string"
    ? { doc_code: payload.source_scope.doc_code } : {}
  const sourceKey = (value: ObjectValue, context: Context) => JSON.stringify([context.doc_code ?? null, context.page ?? null, value])
  function collect(value: unknown, parent: Context) {
    if (Array.isArray(value)) { for (const child of value) collect(child, parent); return }
    if (!object(value)) return
    const context = contextOf(value, parent)
    if (typeof value.text === "string") {
      const key = sourceKey(value, context)
      let entry = bySource.get(key)
      if (!entry) {
        entry = { source_ref: `SRC${entries.length + 1}`, doc_code: context.doc_code,
          page: context.page, evidence: value, contexts: [], occurrences: 0 }
        entries.push(entry)
        bySource.set(key, entry)
      }
      entry.occurrences += 1
      if (!entry.contexts.some(item => JSON.stringify(item) === JSON.stringify(context))) entry.contexts.push(context)
    }
    // A source object can contain further evidence; keep that available to queries too.
    for (const child of Object.values(value)) collect(child, context)
  }
  collect(payload, root)
  function pack(value: unknown, parent: Context): unknown {
    if (Array.isArray(value)) return value.map(child => pack(child, parent))
    if (!object(value)) return value
    const context = contextOf(value, parent)
    const entry = typeof value.text === "string" ? bySource.get(sourceKey(value, context)) : undefined
    if (entry && entry.occurrences > 1) return { $source_ref: entry.source_ref }
    return Object.fromEntries(Object.entries(value).map(([key, child]) => [key, pack(child, context)]))
  }
  const shared = entries.filter(entry => entry.occurrences > 1)
  const original_chars = JSON.stringify(payload).length
  const packed = shared.length ? {
    input: pack(payload, root),
    evidence_sources: shared.map(entry => ({ source_ref: entry.source_ref, doc_code: entry.doc_code, evidence: entry.evidence })),
  } : payload
  const packedChars = JSON.stringify(packed).length
  const usePacked = packedChars < original_chars
  return { view: usePacked ? packed : payload, entries, original_chars,
    model_chars: usePacked ? packedChars : original_chars, referenced_sources: usePacked ? shared.length : 0 }
}

/** A directory, not a substitute for the source. No debug snapshots or raw
 * character-offset checklist are required in the model's first message. */
export function businessEvidenceCatalog(payload: ObjectValue, prepared: PreparedBusinessEvidence) {
  const docs = Array.isArray(payload.documents) ? payload.documents : []
  return {
    ...Object.fromEntries(Object.entries(payload).filter(([key]) => key !== "documents")),
    documents: docs.filter(object).map(doc => ({
      doc_code: doc.doc_code ?? doc.source_scope, type_code: doc.type_code,
      source_filename: doc.source_filename, page_count: doc.page_count,
      fields: Array.isArray(doc.fields) ? doc.fields.filter(object).map(field => ({
        key: field.key, label: field.label, value: field.value,
        suggested_value: field.suggested_value, verification_status: field.verification_status,
        reason: field.reason, scope: field.scope,
      })) : doc.fields,
    })),
    evidence_directory: prepared.entries.map(entry => ({ source_ref: entry.source_ref,
      doc_code: entry.doc_code, page: entry.page,
      field_keys: [...new Set(entry.contexts.map(context => context.field_key).filter(Boolean))],
    })),
  }
}

/** Literal keyword lookup plus document/page/source filters. Return whole source
 * objects (including actual table text and BBox); pagination never cuts a quote. */
export function queryBusinessEvidence(prepared: PreparedBusinessEvidence, input: EvidenceQuery) {
  const terms = (input.query || "").trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
  const matches = prepared.entries.filter(entry => {
    if (input.doc_code !== undefined && entry.doc_code !== input.doc_code) return false
    if (input.page !== undefined && entry.page !== input.page) return false
    if (input.source_ref !== undefined && entry.source_ref !== input.source_ref) return false
    const text = JSON.stringify([entry.evidence, entry.contexts]).toLocaleLowerCase()
    return terms.every(term => text.includes(term))
  })
  const start = Math.max(0, Math.trunc(input.start ?? 0))
  const page = matches.slice(start, start + 6)
  return { delivery: "query", match_count: matches.length, start,
    next_start: start + page.length < matches.length ? start + page.length : null,
    evidence: page.map(entry => ({ source_ref: entry.source_ref, doc_code: entry.doc_code,
      page: entry.page, contexts: entry.contexts, source: entry.evidence })),
    note: matches.length ? "返回已保存的实际证据；按需继续读取或更换查询。"
      : "当前已保存证据未匹配；可改关键词、去掉筛选或使用旧offset读取完整授权输入。未命中不代表原件不存在该字段。" }
}
