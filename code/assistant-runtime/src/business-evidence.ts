/** A lossless model view of the authorized payload. The original stays available
 * through the legacy offset reader; references never cross document boundaries. */
import { createHash, randomUUID } from "node:crypto"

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
  visible_directory: Array<{ source_ref: string; doc_code?: string; page?: number; field_keys: string[] }>
  query_receipts: Array<{ input: EvidenceQuery; result_sha256: string; match_count: number;
    start: number; next_start: number | null; source_refs: string[] }>
}
export type EvidenceQuery = {
  query?: string
  doc_code?: string
  page?: number
  source_ref?: string
  start?: number
}

/** Server-owned receipts from the existing RAG tool, never from model output. */
export type ExternalReceipts = ReturnType<typeof createExternalReceipts>
export function createExternalReceipts(requestID: string, payload: ObjectValue) {
  return { runtime_event: "external_source_receipts" as const, schema_version: 1,
    request_id: requestID, run_id: randomUUID().replaceAll("-", ""),
    task_id: payload.task_id ?? null, task_version: payload.task_version ?? null,
    sources: [] as ObjectValue[], lookups: [] as ObjectValue[] }
}

export function recordRagPassages(receipts: ExternalReceipts | undefined, evidence: unknown[], topK: number, callID: string) {
  const passages = evidence.slice(0, topK).filter(object).map(item => {
    const metadata = object(item.metadata) ? item.metadata : {}
    const content = typeof item.content === "string" ? item.content : ""
    const excerpt = Array.from(content).slice(0, 800).join("")
    const page = Number.isInteger(item.page) && Number(item.page) > 0 ? item.page : null
    const versioned = (item.library === 'shared' && item.owner_id == null
      || item.library === 'personal' && Number.isInteger(item.owner_id) && Number(item.owner_id) > 0)
      && typeof item.content_sha256 === 'string' && /^[a-f0-9]{64}$/.test(item.content_sha256)
      && ['business_rules', 'law', 'project_design'].includes(String(metadata.scope))
    const passage: ObjectValue = { document: typeof item.document_name === "string" ? item.document_name : "",
      document_id: typeof item.document_id === "string" ? item.document_id : null,
      metadata, page, score: item.score ?? null, excerpt,
      ...(versioned ? {library: item.library, owner_id: item.owner_id ?? null, content_sha256: item.content_sha256} : {}),
      content_scope: "excerpt", is_full_text: false,
      chunk_id: typeof metadata.chunk_id === "string" ? metadata.chunk_id : null,
      source_url: typeof metadata.source_url === "string" ? metadata.source_url : null,
      reader_url: typeof metadata.reader_url === "string" ? metadata.reader_url : null,
      excerpt_start: 0, excerpt_end: Array.from(excerpt).length, range_unit: "unicode_codepoints",
      truncated: excerpt !== content }
    if (receipts && callID && typeof passage.document_id === "string" && passage.document_id.trim() && excerpt.trim()
        && (item.page == null || page !== null)
        && (versioned || metadata.scope === undefined || metadata.scope === "business_rules")) {
      const source_ref = `EXT-${receipts.run_id}-${receipts.sources.length + 1}`
      // RAG metadata may contain the original chunk body; persist only the exact
      // delivered excerpt and explicit identity fields, never a hidden full copy.
      const { metadata: _metadata, ...source } = passage
      receipts.sources.push({ ...source, source_ref, tool_name: "rag_search", tool_call_id: callID,
        scope: versioned ? metadata.scope : "business_rules", status: "completed",
        text_sha256: createHash("sha256").update(excerpt, "utf8").digest("hex") })
      passage.external_source_ref = source_ref
    }
    return passage
  })
  receipts?.lookups.push({ tool_name: "rag_search", tool_call_id: callID, status: "completed",
    passage_count: passages.length, registered_count: passages.filter(item => item.external_source_ref).length })
  return passages
}

function object(value: unknown): value is ObjectValue {
  return value !== null && typeof value === "object" && !Array.isArray(value)
}

/** A batch may show only its associated documents while tools retain the
 * complete authorized case. The sidecar is never placed in the first prompt. */
export function visibleBusinessPayload(payload: ObjectValue): ObjectValue {
  if ("visible_document_codes" in payload) {
    const codes = payload.visible_document_codes
    const authorized = payload.authorized_evidence
    if (!Array.isArray(codes) || codes.some(code => typeof code !== "string" || !code.trim())
        || new Set(codes).size !== codes.length || "documents" in payload
        || !object(authorized) || !Array.isArray(authorized.documents)) {
      throw new Error("Invalid visible_document_codes contract")
    }
    const byCode = new Map<string, ObjectValue>()
    for (const doc of authorized.documents) {
      if (!object(doc) || typeof doc.doc_code !== "string" || !doc.doc_code.trim() || byCode.has(doc.doc_code)) {
        throw new Error("Invalid authorized document identity")
      }
      byCode.set(doc.doc_code, doc)
    }
    const documents = codes.map(code => {
      const doc = byCode.get(code)
      if (!doc) throw new Error("Unknown visible document code")
      return doc
    })
    // Codes only select the first prompt; they never change the tool's grant.
    const { authorized_evidence: _authorized, task_version: _version,
      visible_document_codes: _codes, ...visible } = payload
    return { ...visible, documents }
  }
  if (!object(payload.authorized_evidence)) return payload
  // task_version is the whole-task concurrency identity, not a business fact.
  const { authorized_evidence: _authorized, task_version: _version, ...visible } = payload
  return visible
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
  const visible = visibleBusinessPayload(payload)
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
  collect(visible, root)
  const visible_directory = entries.map(entry => ({ source_ref: entry.source_ref,
    doc_code: entry.doc_code, page: entry.page,
    field_keys: [...new Set(entry.contexts.map(context => context.field_key).filter((key): key is string => Boolean(key)))] }))
  if (object(payload.authorized_evidence)) collect(payload.authorized_evidence, root)
  const referenced = new Set<string>()
  function pack(value: unknown, parent: Context): unknown {
    if (Array.isArray(value)) return value.map(child => pack(child, parent))
    if (!object(value)) return value
    const context = contextOf(value, parent)
    const entry = typeof value.text === "string" ? bySource.get(sourceKey(value, context)) : undefined
    if (entry && entry.occurrences > 1) {
      referenced.add(entry.source_ref)
      return { $source_ref: entry.source_ref }
    }
    return Object.fromEntries(Object.entries(value).map(([key, child]) => [key, pack(child, context)]))
  }
  const shared = entries.filter(entry => entry.occurrences > 1)
  const original_chars = JSON.stringify(payload).length
  const visibleChars = JSON.stringify(visible).length
  const packedInput = shared.length ? pack(visible, root) : visible
  const usedSources = shared.filter(entry => referenced.has(entry.source_ref))
  const packed = usedSources.length ? {
    input: packedInput,
    evidence_sources: usedSources.map(entry => ({ source_ref: entry.source_ref, doc_code: entry.doc_code, evidence: entry.evidence })),
  } : visible
  const packedChars = JSON.stringify(packed).length
  const usePacked = packedChars < visibleChars
  return { view: usePacked ? packed : visible, entries, original_chars,
    model_chars: usePacked ? packedChars : visibleChars,
    referenced_sources: usePacked ? usedSources.length : 0, visible_directory, query_receipts: [] }
}

/** A directory, not a substitute for the source. No debug snapshots or raw
 * character-offset checklist are required in the model's first message. */
export function businessEvidenceCatalog(payload: ObjectValue, prepared: PreparedBusinessEvidence) {
  const visible = visibleBusinessPayload(payload)
  const docs = Array.isArray(visible.documents) ? visible.documents : []
  return {
    ...Object.fromEntries(Object.entries(visible).filter(([key]) => key !== "documents")),
    documents: docs.filter(object).map(doc => ({
      doc_id: doc.doc_id,
      doc_code: doc.doc_code ?? doc.source_scope, type_code: doc.type_code,
      source_filename: doc.source_filename, page_count: doc.page_count,
      fields: Array.isArray(doc.fields) ? doc.fields.filter(object).map(field => ({
        key: field.key, label: field.label, value: field.value,
        suggested_value: field.suggested_value, verification_status: field.verification_status,
        reason: field.reason, scope: field.scope,
      })) : doc.fields,
      field_decisions: doc.field_decisions,
      source_sha256: doc.source_sha256,
      // Selected field anchors stay visible even in catalog delivery. Never
      // inline full source text/geometry arrays just to expose this pointer.
      ...(object(doc.sources) ? { sources: Object.fromEntries(Object.entries(doc.sources)
        .filter(([, source]) => object(source)).map(([key, source]) => [key,
          Object.fromEntries(Object.entries(source as ObjectValue).filter(([name]) =>
            ['doc_id', 'doc_code', 'pdf_file', 'source_sha256', 'page', 'block_id',
              'element_id', 'cell_id', 'text_range', 'bbox', 'precision'].includes(name))),
        ])) } : {}),
      // Existing model observations are counterevidence, not new working values.
      // Keep their identity intact without copying the document's full sources.
      ...(object(doc.source_context) && Array.isArray(doc.source_context.visual_observations)
        && doc.source_context.visual_observations.length ? {
          source_context: { visual_observations: doc.source_context.visual_observations },
        } : {}),
      // Keep current rule-facing values and known conflicts in the first view.
      // Full provenance stays available through the authorized evidence tools.
      _rule_fields: object(doc._rule_fields) ? Object.fromEntries(
        Object.entries(doc._rule_fields).filter(([, field]) => object(field)).map(([key, field]) => {
          const row = field as ObjectValue
          return [key, { value: row.value, status: row.status, issues: row.issues,
            source_field_keys: row.source_field_keys, mapping_method: row.mapping_method }]
        }),
      ) : doc._rule_fields,
    })),
    evidence_directory: prepared.visible_directory,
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
  const result = { delivery: "query", match_count: matches.length, start,
    next_start: start + page.length < matches.length ? start + page.length : null,
    evidence: page.map(entry => ({ source_ref: entry.source_ref, doc_code: entry.doc_code,
      page: entry.page, contexts: entry.contexts, source: entry.evidence })),
    note: matches.length ? "返回已保存的实际证据；按需继续读取或更换查询。"
      : "当前已保存证据未匹配；可改关键词、去掉筛选或使用旧offset读取完整授权输入。未命中不代表原件不存在该字段。" }
  prepared.query_receipts.push({ input: Object.fromEntries(Object.entries(input).filter(([, value]) => value !== undefined)),
    result_sha256: createHash("sha256").update(JSON.stringify(result)).digest("hex"),
    match_count: result.match_count, start: result.start, next_start: result.next_start,
    source_refs: result.evidence.map(entry => entry.source_ref) })
  return result
}
