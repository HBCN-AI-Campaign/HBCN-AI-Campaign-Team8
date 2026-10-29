import { describe, expect, test } from "bun:test"
import { businessDelivery, businessOffsets, businessPrompt, businessSlice, readBusinessEvidence, structuredResult, type BusinessEvidenceState } from "./business-mode"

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
    expect(businessDelivery(payload)).toMatchObject({ input_delivery: "sliced", required_slices: manifest.offsets.length })
    expect(businessPrompt("field_resolution", payload, "schema")).not.toContain(JSON.stringify(payload))
    expect(() => businessSlice(payload, -1)).toThrow()
    expect(businessOffsets(payload)).toEqual(manifest.offsets)
  })
  test("small payload is complete; fenced JSON accepts all lines and truncation fails", () => {
    const payload = { parse_run_id: "parse", items: [{ id: "DOC:amount" }] }
    expect(businessPrompt("field_resolution", payload, "schema")).toContain(JSON.stringify(payload))
    expect(structuredResult('```json\n{\n"items":[]\n}\n```')).toEqual({ items: [] })
    expect(structuredResult('{"items":[')).toBeNull()
  })
  test("delivery switches at the 128000 budget: inline up to it, sliced above it", () => {
    const atLimit = { items: [{ id: "DOC:0" }], documents: [{ text: "" }] }
    atLimit.documents[0].text = "x".repeat(128_000 - JSON.stringify(atLimit).length)
    expect(JSON.stringify(atLimit).length).toBe(128_000)
    expect(businessDelivery(atLimit)).toMatchObject({ input_delivery: "inline", required_slices: 0 })
    const inlinePrompt = businessPrompt("field_resolution", atLimit, "schema")
    expect(inlinePrompt).toContain(JSON.stringify(atLimit))
    expect(inlinePrompt).toContain("无需重复读取本轮证据")

    const overLimit = { items: [{ id: "DOC:0" }], documents: [{ text: "" }] }
    overLimit.documents[0].text = "x".repeat(128_001 - JSON.stringify(overLimit).length)
    expect(JSON.stringify(overLimit).length).toBe(128_001)
    expect(businessDelivery(overLimit)).toMatchObject({ input_delivery: "sliced", required_slices: 9 })
    const slicedPrompt = businessPrompt("field_resolution", overLimit, "schema")
    expect(slicedPrompt).not.toContain(JSON.stringify(overLimit))
    expect(slicedPrompt).toContain("按业务需要自主查阅")
    expect(slicedPrompt).not.toContain("必须先用证据读取工具")
    expect(slicedPrompt).toContain(`sha256=${businessDelivery(overLimit).input_sha256}`)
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
