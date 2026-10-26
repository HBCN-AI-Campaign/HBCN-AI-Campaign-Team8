import { createHash } from "node:crypto"

const SLICE_CHARS = 16_000
// Keep a document-sized input in the existing SDK context rather than requiring
// one model round trip per slice. Larger inputs retain the lossless tool path.
const INLINE_CHARS = 128_000

/** No source is dropped: the manifest identifies the full immutable input. */
export function businessSlice(payload: Record<string, unknown>, offset?: number) {
  const text = JSON.stringify(payload)
  const manifest = { total_chars: text.length, sha256: createHash("sha256").update(text).digest("hex"), slice_chars: SLICE_CHARS }
  if (offset === undefined) return { ...manifest, offsets: Array.from({ length: Math.ceil(text.length / SLICE_CHARS) }, (_, i) => i * SLICE_CHARS) }
  if (!Number.isInteger(offset) || offset < 0 || offset > text.length) throw new Error("Invalid business evidence offset")
  const end = Math.min(offset + SLICE_CHARS, text.length)
  return { ...manifest, offset, end, next_offset: end < text.length ? end : null, text: text.slice(offset, end) }
}

export function businessOffsets(payload: Record<string, unknown>) {
  const text = JSON.stringify(payload)
  return Array.from({ length: Math.ceil(text.length / SLICE_CHARS) }, (_, i) => i * SLICE_CHARS)
}

export function businessInputInfo(payload: Record<string, unknown>) {
  const manifest = businessSlice(payload)
  return { input_chars: manifest.total_chars, input_sha256: manifest.sha256, input_delivery: manifest.total_chars <= INLINE_CHARS ? "inline" : "tool_slices", required_slices: manifest.total_chars <= INLINE_CHARS ? 0 : businessOffsets(payload).length }
}

export type BusinessEvidenceState = { business_read_offsets?: number[] }

/** Shared by the SDK tool and offline tests; state belongs to one run. */
export function readBusinessEvidence(payload: Record<string, unknown>, state: BusinessEvidenceState, requestedOffset?: number) {
  const offsets = businessOffsets(payload)
  const seen = new Set(state.business_read_offsets || [])
  if (requestedOffset !== undefined && !offsets.includes(requestedOffset)) throw new Error("Use an offset from the business evidence manifest")
  const unread = offsets.filter(offset => !seen.has(offset))
  // A repeated offset advances instead of retransmitting the same evidence.
  const offset = requestedOffset !== undefined && !seen.has(requestedOffset) ? requestedOffset : unread[0]
  const slice = businessSlice(payload, offset ?? JSON.stringify(payload).length)
  if (!("text" in slice)) throw new Error("Business evidence slice missing")
  if (offset !== undefined) seen.add(offset)
  state.business_read_offsets = [...seen]
  const remaining = offsets.filter(item => !seen.has(item))
  return { ...slice, next_offset: remaining[0] ?? null, complete: remaining.length === 0, remaining_offsets: remaining.length, already_complete: offset === undefined }
}

export function businessPrompt(operation: string, payload: Record<string, unknown>, instructions: string) {
  const text = JSON.stringify(payload)
  return [
    "业务结构化执行：只输出JSON，完整保留所有items.id；不输出思维链。不写数据库、不作最终贷款批准。",
    `operation=${operation}`, instructions,
    text.length <= INLINE_CHARS ? `完整授权输入（已全部提供，无需为读取输入调用工具）：\n${text}` : [
      "完整输入由read_authorized_evidence工具提供，无原文截断。清单：", JSON.stringify(businessSlice(payload)),
      "调用证据工具读取业务输入。每次省略offset时工具会自动给出下一个未读分片；不要重复同一offset。收到complete=true后立即逐个items返回完整JSON。",
      "不得等待更多工具调用才输出；局部无法判断说明具体缺口，其他项继续。",
    ].join("\n"),
  ].join("\n")
}

export function structuredResult(answer: string): Record<string, unknown> | null {
  const text = answer.trim().replace(/^```(?:json)?\s*\n?/, "").replace(/\s*```$/, "")
  try {
    const value = JSON.parse(text)
    return value && typeof value === "object" && Array.isArray(value.items) ? value : null
  } catch { return null }
}
