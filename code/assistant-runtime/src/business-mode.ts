import { createHash } from "node:crypto"
import { businessEvidenceCatalog, prepareBusinessEvidence, visibleBusinessPayload, type PreparedBusinessEvidence } from "./business-evidence"
import { BUSINESS_RESULT_TOOL } from './business-result'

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

export function businessInputInfo(payload: Record<string, unknown>, prepared = prepareBusinessEvidence(payload)) {
  return { ...businessDelivery(payload), model_input_chars: prepared.model_chars,
    model_input_sha256: digest(JSON.stringify(prepared.view)),
    evidence_scope: visibleBusinessPayload(payload) !== payload ? 'batch_visible_plus_authorized_task' : 'whole_authorized_task',
    model_input_delivery: prepared.model_chars <= INLINE_LIMIT ? "inline" : "catalog",
    referenced_sources: prepared.referenced_sources, available_sources: prepared.entries.length,
    evidence_query_receipts: prepared.query_receipts }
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

export function businessPrompt(operation: string, payload: Record<string, unknown>, instructions: string,
  prepared: PreparedBusinessEvidence = prepareBusinessEvidence(payload)) {
  const head = [
    operation === 'rule_review'
      ? `业务规则初判：通过 ${BUSINESS_RESULT_TOOL} 工具提交审核结果，完整保留 items.id。可自主拆成多次较小的工具调用，已完成项先提交；根据工具回执的pending_ids继续完成剩余项，全部接收后简短结束，不在正文重复结果。不写数据库、不作最终贷款批准。`
      : "业务结构化执行：只输出JSON，完整保留所有items.id；不输出思维链。不写数据库、不作最终贷款批准。",
    `operation=${operation}`, instructions,
  ]
  const delivery = businessInputInfo(payload, prepared)
  const scoped = visibleBusinessPayload(payload) !== payload
  const promptChars = scoped ? delivery.model_input_chars : delivery.input_chars
  const promptHash = scoped ? delivery.model_input_sha256 : delivery.input_sha256
  const sourceInstructions = "证据对象中的$source_ref指向evidence_sources同名source_ref的完整原文，来源ID只是读取索引；输出evidence_refs仍用真实doc_code/page/text及可用BBox。可随时按query关键词、doc_code、page或source_ref调用read_authorized_evidence查原文；多词query需同时字面命中；零命中不等于缺源，可按目录改用单个原文关键词或空query配合文档/页码/source_ref，按需沿next_start或跨页续读。先用已有适用范围、许可和换算约定说明已知部分；人工动作仅指向本项仍缺的具体信息，区分未定的对应关系与确需而尚缺的适用时点报价，不重索已有资料。知识库和法宝仍可自主调用。"
  if (delivery.model_input_delivery === "inline") {
    return [...head,
      scoped ? "本批规则与关联材料已内联；整单其他获授权材料可按需通过证据工具查询，不必预先逐件读取。"
        : "完整授权输入已全部内联在下面，无需重复读取本轮证据；相同原文只保留一份引用。",
      sourceInstructions,
      `${scoped ? "本批可见输入" : "完整授权输入"}（${promptChars} 字符，sha256=${promptHash}；去重视图 ${prepared.model_chars} 字符）：\n${JSON.stringify(prepared.view)}`,
    ].join("\n")
  }
  return [...head,
    `${scoped ? "本批可见输入" : "授权输入原始"} ${promptChars} 字符（sha256=${promptHash}）；下面是分析条目、当前值和证据目录，不是全部原文。完整输入保留在本次证据工具中。`,
    sourceInstructions,
    "按业务需要自主查阅相关原文、候选及适用授信范围，已知冲突和缺口据实说明，独立项继续。不需要按字符遍历全部输入。旧offset接口保留：显式传offset时每次返回16000字符和next_offset，用于查看未索引的完整JSON。",
    `材料与证据目录：\n${JSON.stringify(businessEvidenceCatalog(payload, prepared))}`,
  ].join("\n")
}

export function structuredResult(answer: string): Record<string, unknown> | null {
  const text = answer.trim().replace(/^```(?:json)?\s*\n?/, "").replace(/\s*```$/, "")
  try {
    const value = JSON.parse(text)
    return value && typeof value === "object" && Array.isArray(value.items) ? value : null
  } catch { return null }
}
