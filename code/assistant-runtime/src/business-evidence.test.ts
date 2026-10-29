import { describe, expect, test } from "bun:test"
import { prepareBusinessEvidence, queryBusinessEvidence } from "./business-evidence"
import { businessInputInfo, businessPrompt, readBusinessEvidence } from "./business-mode"

describe("authorized business evidence model view", () => {
  test("repeated source tables round-trip without losing cells, identifiers or provenance", () => {
    const source = { block_id: "p2b1", page: 2, bbox: [0.1, 0.2, 0.8, 0.4],
      text: '<table><tr><td>synthetic account 000012345</td><td>USD 123.40</td></tr></table>'.repeat(120) }
    const payload = { items: [{ id: "PAY:account" }], documents: [{ doc_code: "PAY", fields: [
      { key: "account", value: "000012345", candidates: [{ value: "000012345", evidence: [source] }] },
      { key: "amount", value: "123.40", evidence_refs: [source] },
    ] }] }
    const before = JSON.stringify(payload)
    const prepared = prepareBusinessEvidence(payload)
    const view = prepared.view as { input: unknown; evidence_sources: Array<{ source_ref: string; evidence: unknown }> }
    const sources = new Map(view.evidence_sources.map(entry => [entry.source_ref, entry.evidence]))
    function restore(value: unknown): unknown {
      if (Array.isArray(value)) return value.map(restore)
      if (!value || typeof value !== "object") return value
      const record = value as Record<string, unknown>
      if (Object.keys(record).length === 1 && typeof record.$source_ref === "string") return sources.get(record.$source_ref)
      return Object.fromEntries(Object.entries(record).map(([key, child]) => [key, restore(child)]))
    }
    expect(restore(view.input)).toEqual(payload)
    expect(JSON.stringify(payload)).toBe(before)
    expect(prepared.model_chars).toBeLessThan(prepared.original_chars)
    const read = queryBusinessEvidence(prepared, { doc_code: "PAY", page: 2, query: "000012345 USD" })
    expect(read.evidence).toHaveLength(1)
    expect(read.evidence[0].source).toEqual(source)
    expect(queryBusinessEvidence(prepared, { source_ref: read.evidence[0].source_ref }).evidence[0].source).toEqual(source)
  })

  test("same-looking blocks retain document scope and actual page; no match is an explicit gap", () => {
    const source = { block_id: "p1b1", page: 1, text: "Beneficiary synthetic 0012300" }
    const payload = { documents: ["A", "B"].map(doc_code => ({ doc_code, fields: [
      { key: "payee_account", label: "收款账号", candidates: [{ evidence: [source, source] }] },
    ] })) }
    const prepared = prepareBusinessEvidence(payload)
    expect(prepared.entries).toHaveLength(2)
    const read = queryBusinessEvidence(prepared, { doc_code: "B", page: 1, query: "BENEFICIARY" })
    expect(read.evidence).toHaveLength(1)
    expect(read.evidence[0].doc_code).toBe("B")
    expect(queryBusinessEvidence(prepared, { doc_code: "A", page: 2, query: "Beneficiary" }).evidence).toEqual([])
    expect(queryBusinessEvidence(prepared, { query: "absent keyword" }).note).toContain("未命中不代表原件不存在")
    expect(queryBusinessEvidence(prepared, { doc_code: "A", query: "payee_account" }).match_count).toBe(1)
  })

  test("query pagination preserves complete quotes while legacy offsets reconstruct the original input", () => {
    const payload = { documents: [{ doc_code: "LONG", sources: Array.from({ length: 8 }, (_, i) => ({
      page: i + 1, text: `synthetic original page ${i + 1}:` + "x".repeat(17000),
    })) }] }
    const prepared = prepareBusinessEvidence(payload)
    const first = queryBusinessEvidence(prepared, { doc_code: "LONG", query: "synthetic" })
    expect(first.next_start).toBe(6)
    expect(first.evidence[0].source.text).toBe(payload.documents[0].sources[0].text)
    const last = queryBusinessEvidence(prepared, { query: "synthetic", start: first.next_start! })
    expect(last.evidence).toHaveLength(2)
    expect(last.next_start).toBeNull()
    const state = {}; const parts: string[] = []; let offset: number | null = 0
    while (offset !== null) {
      const part = readBusinessEvidence(payload, state, offset)
      parts.push(part.text); offset = part.next_offset
    }
    expect(parts.join("")).toBe(JSON.stringify(payload))
    const prompt = businessPrompt("field_resolution", { ...payload, items: [{ id: "LONG:account" }] }, "schema")
    expect(prompt).toContain('"id":"LONG:account"')
    expect(prompt).toContain("下面是分析条目、当前值和证据目录，不是全部原文")
    expect(prompt).not.toContain("必须先用证据读取工具")
    expect(prompt).not.toContain("x".repeat(1000))
    expect(businessInputInfo(payload).model_input_delivery).toBe("catalog")
  })
})
