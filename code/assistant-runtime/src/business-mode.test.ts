import { describe, expect, test } from "bun:test"
import { businessCursor, businessOffsets, businessPrompt, businessSlice, structuredResult } from "./business-mode"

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
    let cursor: number | undefined
    const seen: number[] = []
    while (true) {
      const next = businessCursor(payload, cursor)
      if (next === null) break
      seen.push(next)
      cursor = next
    }
    expect(seen).toEqual(manifest.offsets)
  })
  test("small payload is complete; fenced JSON accepts all lines and truncation fails", () => {
    const payload = { parse_run_id: "parse", items: [{ id: "DOC:amount" }] }
    expect(businessPrompt("field_resolution", payload, "schema")).toContain(JSON.stringify(payload))
    expect(structuredResult('```json\n{\n"items":[]\n}\n```')).toEqual({ items: [] })
    expect(structuredResult('{"items":[')).toBeNull()
  })
  test("cursor reads converge before the complete item envelope is accepted", () => {
    const payload = { items: [{ id: "DOC:a" }, { id: "DOC:b" }, { id: "DOC:c" }], documents: [{ text: "x".repeat(40_000) }] }
    let cursor: number | undefined
    let complete = false
    let reads = 0
    while (!complete) {
      const next = businessCursor(payload, cursor)
      expect(next).not.toBeNull()
      const part = businessSlice(payload, next!)
      reads += 1
      complete = part.next_offset === null
      cursor = next!
      expect(reads).toBeLessThan(10)
    }
    const result = structuredResult(JSON.stringify({ items: payload.items.map(item => ({ id: item.id, value: null, verification_status: "needs_review", reason: "缺口", evidence_refs: [] })) }))
    expect(result?.items).toHaveLength(3)
    expect(reads).toBeGreaterThan(1)
  })
})
