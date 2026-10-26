import { createHash } from "node:crypto"

const SLICE_CHARS = 16_000

/** No source is dropped: the manifest identifies the full immutable input. */
export function businessSlice(payload: Record<string, unknown>, offset?: number) {
  const text = JSON.stringify(payload)
  const manifest = { total_chars: text.length, sha256: createHash("sha256").update(text).digest("hex"), slice_chars: SLICE_CHARS }
  if (offset === undefined) return { ...manifest, offsets: Array.from({ length: Math.ceil(text.length / SLICE_CHARS) }, (_, i) => i * SLICE_CHARS) }
  if (!Number.isInteger(offset) || offset < 0 || offset > text.length) throw new Error("Invalid business evidence offset")
  const end = Math.min(offset + SLICE_CHARS, text.length)
  return { ...manifest, offset, end, next_offset: end < text.length ? end : null, text: text.slice(offset, end) }
}

export function businessPrompt(operation: string, payload: Record<string, unknown>, instructions: string) {
  const text = JSON.stringify(payload)
  return [
    "业务结构化执行：只输出JSON，完整保留所有items.id；不输出思维链。不写数据库、不作最终贷款批准。",
    `operation=${operation}`, instructions,
    text.length <= SLICE_CHARS ? `完整授权输入：\n${text}` : [
      "完整输入由read_authorized_evidence工具提供，无原文截断。清单：", JSON.stringify(businessSlice(payload)),
      "必须用工具offset按需连续读取全部相关原文/规则/上下文，offset和sha256用于追溯；不能把未读片段声称为已读。",
      "读取后逐个items返回结果。局部无法判断说明具体缺口，其他项继续。",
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
