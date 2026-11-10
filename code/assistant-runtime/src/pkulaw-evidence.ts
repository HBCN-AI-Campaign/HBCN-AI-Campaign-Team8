import { createHash } from "node:crypto"
import contract from "../../rag-service/app/contracts/pkulaw-law-search.json"
import type { ExternalReceipts } from "./business-evidence"

const searchTool = "pkulaw-law-search_search_article"
const getTool = "pkulaw-law-search_get_article"
const lawsTool = "pkulaw-law-search_search_laws"
const articlesTool = "pkulaw-law-search_search_law_articles"
const recordSchema = contract.tools.get_article.outputSchema
const recordFields = Object.keys(recordSchema.properties)
const metadataFields = recordFields.filter(key => key !== "article" && key !== "url")
type Value = Record<string, unknown>
type HookResult = { output?: unknown; content?: string | readonly unknown[]; metadata?: unknown }
export type PkulawHookEvent = {
  tool: string; sessionID: string; id: string
} & ({ status: "completed"; result: HookResult } | { status: "error" })

const object = (value: unknown): value is Value => value !== null && typeof value === "object" && !Array.isArray(value)

// The same reviewed JSON contract is used by the existing RAG adapter. Decode
// only a complete JSON payload, never prose, markdown or model-written sources.
function records(event: PkulawHookEvent & { status: "completed" }): Value[] | undefined {
  let payload = event.result.output
  if (payload === undefined) {
    const content = event.result.content
    if (typeof content === "string") payload = content
    else if (Array.isArray(content) && content.length === 1 && object(content[0]) && content[0].type === "text") payload = content[0].text
  }
  if (typeof payload === "string") {
    try { payload = JSON.parse(payload) } catch { return undefined }
  }
  if (!object(payload)) return undefined
  let rows = event.tool === getTool ? [payload] : payload.result
  if (event.tool === lawsTool || event.tool === articlesTool) {
    if (!Array.isArray(rows) || !rows.every(object)) return undefined
    rows = rows.map(row => ({ ...row, title: event.tool === lawsTool ? row.title : row.law_title,
      article: event.tool === lawsTool ? '' : row.article_content, lib: row.library, url: row.citation }))
  }
  if (!Array.isArray(rows) || !rows.every(row => object(row)
    && recordSchema.required.every(key => typeof row[key] === "string"))) return undefined
  return rows as Value[]
}

function sourceURL(value: string): string | null {
  try {
    const url = new URL(value)
    if (url.protocol === "https:" && (url.hostname === "pkulaw.com" || url.hostname.endsWith(".pkulaw.com"))
      && !url.username && !url.password && (!url.port || url.port === "443")) return value
  } catch { /* Missing or invalid provider URL is never reconstructed. */ }
  return null
}

/** Called only with a server-owned receipt for the SDK event's active session. */
export function recordPkulawResult(receipts: ExternalReceipts, event: PkulawHookEvent): string | undefined {
  if (![searchTool, getTool, lawsTool, articlesTool].includes(event.tool) || !event.id) return undefined
  let lookup = receipts.lookups.find(row => row.tool_name === event.tool && row.tool_call_id === event.id)
  if (!lookup) {
    lookup = { tool_name: event.tool, tool_call_id: event.id, status: event.status === "error" ? "failed" : "completed",
      record_count: 0, registered_count: 0 }
    receipts.lookups.push(lookup)
    if (event.status === "error") lookup.reason = "pkulaw_tool_error"
    else {
      const rows = records(event)
      if (rows === undefined) lookup.reason = "pkulaw_contract_mismatch"
      else {
        lookup.record_count = rows.length
        let noBody = 0, noIdentity = 0, invalidURL = 0
        for (const row of rows) {
          if (!(row.article as string).trim()) { noBody++; continue }
          if (!(row.gid as string).trim() || !(row.title as string).trim()) { noIdentity++; continue }
          const excerpt = row.article as string
          const url = sourceURL(row.url as string)
          if (row.url && !url) invalidURL++
          receipts.sources.push({
            source_ref: `EXT-${receipts.run_id}-${receipts.sources.length + 1}`,
            tool_name: event.tool, tool_call_id: event.id, status: "completed", scope: "law", source_type: "pkulaw",
            document_id: `pkulaw:${row.gid}`, document: row.title, page: null,
            excerpt, content_scope: "excerpt", is_full_text: false,
            excerpt_start: 0, excerpt_end: Array.from(excerpt).length, range_unit: "unicode_codepoints", truncated: false,
            text_sha256: createHash("sha256").update(excerpt, "utf8").digest("hex"),
            source_url: url, reader_url: url,
            provider_metadata: Object.fromEntries([...metadataFields, 'article_number', 'article_label']
              .filter(key => row[key] !== undefined).map(key => [key, row[key]])),
          })
        }
        lookup.registered_count = receipts.sources.filter(row => row.tool_name === event.tool && row.tool_call_id === event.id).length
        if (!rows.length) lookup.reason = "pkulaw_empty_result"
        else if (!lookup.registered_count) lookup.reason = noIdentity ? "pkulaw_missing_identity" : "pkulaw_no_body"
        if (noBody) lookup.no_body_count = noBody
        if (noIdentity) lookup.missing_identity_count = noIdentity
        if (invalidURL) lookup.invalid_url_count = invalidURL
      }
    }
  }
  if (event.status !== "completed") return undefined
  return JSON.stringify({ external_source_receipts: {
    lookup,
    sources: receipts.sources.filter(row => row.tool_name === event.tool && row.tool_call_id === event.id)
      .map(row => ({ ...row, external_source_ref: row.source_ref })),
    citation_note: "引用仅使用本次服务器external_source_ref、page=null及逐字excerpt。按条或片段不是整部法规全文；provider_metadata仅为提供方报告，效力与适用性未独立核验。未登记来源时明确记录缺口，不凭标题推断要求，并继续独立项。",
  } })
}

/** Append receipts before the SDK normalizes/delivers this result to the model. */
export function attachPkulawReceipt(receipts: ExternalReceipts, event: PkulawHookEvent) {
  const annotation = recordPkulawResult(receipts, event)
  if (event.status !== "completed" || annotation === undefined) return
  const content = event.result.content
  const blocks = typeof content === "string" ? [{ type: "text", text: content }]
    : content ? [...content] : event.result.output === undefined ? []
      : [{ type: "text", text: typeof event.result.output === "string" ? event.result.output : JSON.stringify(event.result.output) }]
  if (!blocks.some(block => object(block) && block.type === "text" && block.text === annotation)) {
    event.result.content = [...blocks, { type: "text", text: annotation }]
  }
}
