import { createHash } from "node:crypto"

const SLICE_CHARS = 16_000
/** Payloads above this are not inlined. A prompt that large gets compacted or clipped
 *  upstream, which drops evidence silently; those runs read slices through the tool instead. */
const INLINE_LIMIT = 128_000

function digest(text: string) {
  return createHash("sha256").update(text).digest("hex")
}

/** Decides how this run delivers its authorized input, and reports it truthfully. */
export function businessDelivery(payload: Record<string, unknown>) {
  const text = JSON.stringify(payload)
  const inline = text.length <= INLINE_LIMIT
  return {
    input_chars: text.length,
    input_sha256: digest(text),
    input_delivery: inline ? "inline" as const : "sliced" as const,
    required_slices: inline ? 0 : Math.ceil(text.length / SLICE_CHARS),
  }
}

/** No source is dropped: the manifest identifies the full immutable input. */
export function businessSlice(payload: Record<string, unknown>, offset?: number) {
  const text = JSON.stringify(payload)
  const manifest = { total_chars: text.length, sha256: digest(text), slice_chars: SLICE_CHARS }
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
  return businessDelivery(payload)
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
  const head = [
    "业务结构化执行：只输出JSON，完整保留所有items.id；不输出思维链。不写数据库、不作最终贷款批准。",
    `operation=${operation}`, instructions,
  ]
  const delivery = businessDelivery(payload)
  if (delivery.input_delivery === "inline") {
    // The model must not spend the turn re-reading what it already has. The prompt says so,
    // and the evidence tool returns nothing readable for these runs.
    return [...head,
      "完整授权输入已全部内联在下面；本轮没有任何可调用的工具，也不要请求读取文件或证据，直接依据下面的完整输入输出JSON。",
      `完整授权输入（共 ${delivery.input_chars} 字符，sha256=${delivery.input_sha256}）：\n${JSON.stringify(payload)}`,
    ].join("\n")
  }
  const offsets = businessOffsets(payload)
  return [...head,
    `授权输入共 ${delivery.input_chars} 字符（sha256=${delivery.input_sha256}），超出单次内联预算，因此没有内联。`,
    `必须先用证据读取工具按 offset 读完全部分片，再输出JSON：分片大小 ${SLICE_CHARS} 字符，共 ${delivery.required_slices} 片，offsets=[${offsets.join(", ")}]；每次读取后按 next_offset 继续，读到 complete=true 表示读完。`,
    "只依据实际读到的分片作答，不臆造未读取的内容。",
  ].join("\n")
}

export function structuredResult(answer: string): Record<string, unknown> | null {
  const text = answer.trim().replace(/^```(?:json)?\s*\n?/, "").replace(/\s*```$/, "")
  try {
    const value = JSON.parse(text)
    return value && typeof value === "object" && Array.isArray(value.items) ? value : null
  } catch { return null }
}
