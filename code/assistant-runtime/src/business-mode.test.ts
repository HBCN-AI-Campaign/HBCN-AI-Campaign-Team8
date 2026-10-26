import { describe, expect, test } from "bun:test"
import { businessOffsets, businessPrompt, businessSlice, readBusinessEvidence, structuredResult, type BusinessEvidenceState } from "./business-mode"

describe("business execution input and JSON", () => {
  test("all long evidence is readable with stable offsets and hash", () => {
    const payload = { items: [{ id: "DOC:amount" }], documents: Array.from({ length: 25 }, (_, i) => ({ page: i + 1, text: "原文".repeat(5000) + i })) }
    const manifest = businessSlice(payload)
    if (!("offsets" in manifest)) throw new Error("manifest missing")
    const parts = manifest.offsets.map(offset => businessSlice(payload, offset))
    expect(parts.map(part => "text" in part ? part.text : "").join("")).toBe(JSON.stringify(payload))
    expect(new Set(parts.map(part => part.sha256)).size).toBe(1)
    const last = parts.at(-1)!
    expect("next_offset" in last ? last.next_offset : undefined).toBeNull()
    expect(businessPrompt("field_resolution", payload, "schema")).toContain("offset")
    expect(() => businessSlice(payload, -1)).toThrow()
    expect(businessOffsets(payload)).toEqual(manifest.offsets)
  })
  test("small payload is complete; fenced JSON accepts all lines and truncation fails", () => {
    const payload = { parse_run_id: "parse", items: [{ id: "DOC:amount" }] }
    expect(businessPrompt("field_resolution", payload, "schema")).toContain(JSON.stringify(payload))
    expect(structuredResult('```json\n{\n"items":[]\n}\n```')).toEqual({ items: [] })
    expect(structuredResult('{"items":[')).toBeNull()
  })
  test("document-sized input is verbatim in context; larger input keeps a full manifest", () => {
    const payload = { items: Array.from({ length: 15 }, (_, i) => ({ id: `DOC:${i}` })), documents: [{ text: "x".repeat(113_000) }] }
    expect(businessPrompt("field_resolution", payload, "schema")).toContain(JSON.stringify(payload))
    const large = { ...payload, documents: [{ text: "x".repeat(140_000) }] }
    const prompt = businessPrompt("field_resolution", large, "schema")
    expect(prompt).toContain(JSON.stringify(businessSlice(large)))
    expect(prompt).not.toContain(JSON.stringify(large))
  })
  test("cursor reads converge before the complete item envelope is accepted", () => {
    const payload = { items: [{ id: "DOC:a" }, { id: "DOC:b" }, { id: "DOC:c" }], documents: [{ text: "x".repeat(40_000) }] }
    const state: BusinessEvidenceState = {}
    const texts: string[] = []
    let complete = false
    let reads = 0
    while (!complete) {
      const part = readBusinessEvidence(payload, state)
      texts.push(part.text)
      reads += 1
      complete = part.complete
      expect(part.remaining_offsets).toBe(businessOffsets(payload).length - reads)
      expect(reads).toBeLessThan(10)
    }
    expect(texts.join("")).toBe(JSON.stringify(payload))
    expect(readBusinessEvidence(payload, state)).toMatchObject({ text: "", complete: true, already_complete: true })
    expect(readBusinessEvidence(payload, state, 0)).toMatchObject({ text: "", complete: true, already_complete: true })
    const result = structuredResult(JSON.stringify({ items: payload.items.map(item => ({ id: item.id, value: null, verification_status: "needs_review", reason: "缺口", evidence_refs: [] })) }))
    expect(result?.items).toHaveLength(3)
    expect(reads).toBeGreaterThan(1)
  })
  test("repeated and out-of-order offsets cannot skip unread evidence or reset a completed run", () => {
    const payload = { text: "x".repeat(40_000) }
    const state: BusinessEvidenceState = {}
    expect(readBusinessEvidence(payload, state, 32_000)).toMatchObject({ offset: 32_000, next_offset: 0, complete: false })
    expect(readBusinessEvidence(payload, state, 32_000)).toMatchObject({ offset: 0, next_offset: 16_000, complete: false })
    expect(readBusinessEvidence(payload, state)).toMatchObject({ offset: 16_000, next_offset: null, complete: true })
    expect(readBusinessEvidence(payload, state).text).toBe("")
    expect(() => readBusinessEvidence(payload, {}, 1)).toThrow()
    expect(readBusinessEvidence(payload, {}).offset).toBe(0)
  })
})
