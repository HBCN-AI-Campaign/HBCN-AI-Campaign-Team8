import { describe, expect, test } from "bun:test"
import { businessEvidenceCatalog, prepareBusinessEvidence, queryBusinessEvidence } from "./business-evidence"
import { businessInputInfo, businessPrompt, readBusinessEvidence } from "./business-mode"
import { Schema, SchemaRepresentation } from "effect"
import { businessResultSchema } from "./business-result"

describe("authorized business evidence model view", () => {
  test("SDK result schema keeps explicit field and original-cell selectors", () => {
    const decode = Schema.decodeUnknownSync(SchemaRepresentation.fromJsonSchemaDocument({
      dialect: 'draft-2020-12', schema: businessResultSchema, definitions: {},
    }) as Schema.Codec<unknown>)
    const ref = { doc_code: 'PI', page: 1, text: 'AB', field_key: 'amount',
      cell_id: 'selected', text_range: [0,2], source_sha256: 'a'.repeat(64) }
    const result = { items: [{ id: 'R1', status: 'pass', reason: 'Compared.', evidence_refs: [ref] }] }
    expect(decode(JSON.parse(JSON.stringify(result)))).toEqual(result)
  })

  test("catalog preserves selected field anchors and their real field keys without raw geometry", () => {
    const anchor = { page: 1, source_sha256: 'a'.repeat(64), cell_id: 'selected',
      block_id: 'b', element_id: 'e', text_range: [0, 2], bbox: [.6,.3,.7,.4] }
    const payload = { visible_document_codes: ['PI'], authorized_evidence: { documents: [
      { doc_id: 54, doc_code: 'PI', source_sha256: 'a'.repeat(64), fields: { amount: 'AB' },
        sources: { amount: { ...anchor, text: 'X'.repeat(130_000), source_geometry: { raw: true } } } },
      { doc_code: 'OTHER', sources: { amount: { ...anchor, cell_id: 'private-other' } } },
    ] } }
    const before = JSON.stringify(payload)
    const prepared = prepareBusinessEvidence(payload)
    expect(businessInputInfo(payload, prepared).model_input_delivery).toBe('catalog')
    const catalog = businessEvidenceCatalog(payload, prepared)
    expect(catalog.documents[0].sources).toEqual({ amount: anchor })
    expect(catalog.documents[0].source_sha256).toBe('a'.repeat(64))
    const prompt = businessPrompt('rule_review', payload, 'schema', prepared)
    expect(prompt).toContain('selected')
    expect(prompt).not.toContain('private-other')
    expect(prompt).not.toContain('X'.repeat(1000))
    expect(JSON.stringify(payload)).toBe(before)
  })

  test("catalog exposes existing visible observations intact alongside conflicting OCR", () => {
    const observation = { label: "Reference", text: "Alternative", page: 1,
      visual_state: "selected", reason: "Marked option", method: "vision_image",
      source_kind: "model_visual_observation", text_origin: "model_transcription",
      source_pdf_sha256: "synthetic-pdf-sha", page_image_sha256: "synthetic-image-sha",
      block_id: null, bbox: null }
    const ocr = { page: 1, text: "Conflicting OCR " + "X".repeat(130_000) }
    const visible = { doc_code: "PAY", fields: { reference: "OCR working value" },
      source_context: { visual_observations: [observation], pages: [ocr] } }
    const payload = { visible_document_codes: ["PAY", "PLAIN"], authorized_evidence: { documents: [
      visible, { doc_code: "PLAIN", fields: { reference: "unchanged" } },
      { doc_code: "OTHER", source_context: { visual_observations: [{ ...observation, text: "Hidden observation" }] } },
    ] } }
    const before = JSON.stringify(payload)
    const prepared = prepareBusinessEvidence(payload)
    expect(businessInputInfo(payload, prepared).model_input_delivery).toBe("catalog")
    const catalog = businessEvidenceCatalog(payload, prepared)
    expect(catalog.documents[0].source_context).toEqual({ visual_observations: [observation] })
    expect(catalog.documents[0].fields).toEqual(visible.fields)
    expect(catalog.documents[1]).not.toHaveProperty("source_context")
    const prompt = businessPrompt("rule_review", payload, "schema", prepared)
    expect(prompt).toContain(JSON.stringify(observation))
    expect(prompt).not.toContain("Hidden observation")
    expect(prompt).not.toContain("X".repeat(1000))
    expect(queryBusinessEvidence(prepared, { doc_code: "PAY", query: "Alternative" }).evidence[0].source).toEqual(observation)
    expect(queryBusinessEvidence(prepared, { doc_code: "PAY", query: "Conflicting OCR" }).evidence[0].source).toEqual(ocr)
    expect(JSON.stringify(payload)).toBe(before)
  })

  test("catalog retains numeric document identity for relationship endpoints", () => {
    const documents = [
      { doc_id: 8, doc_code: "PAY-01", type_code: "PAYMENT_INSTRUCTION" },
      { doc_id: 4, doc_code: "CONTRACT-01", type_code: "COMMERCIAL_CONTRACT" },
      { doc_id: 5, doc_code: "INVOICE-01", type_code: "PROFORMA_INVOICE" },
    ].map(doc => ({ ...doc, sources: [{ page: 1, text: doc.doc_code + "x".repeat(130_000) }] }))
    const payload = { documents, items: [{ id: "PAY-01" }] }
    const before = JSON.stringify(payload)
    const prepared = prepareBusinessEvidence(payload)
    expect(businessInputInfo(payload, prepared).model_input_delivery).toBe("catalog")
    const catalog = businessEvidenceCatalog(payload, prepared)
    expect(catalog.documents.map(doc => [doc.doc_id, doc.doc_code])).toEqual([
      [8, "PAY-01"], [4, "CONTRACT-01"], [5, "INVOICE-01"],
    ])
    expect(JSON.stringify(payload)).toBe(before)
  })

  test("catalog retains current field uncertainty and rule projection without duplicating full sources", () => {
    const source = { page: 1, text: "Original ambiguous rate evidence " + "Z".repeat(130_000) }
    const doc = { doc_code: "DD", fields: { interest_rate: "1Y LPR minus 3%" },
      field_decisions: { interest_rate: { working_value: "1Y LPR minus 3%",
        verification_status: "needs_review", reason: "Selection mark is ambiguous",
        reminder: "Check the original rate checkbox" } },
      _rule_fields: { interest_rate: { value: "1Y LPR plus 3%", status: "conflict",
        issues: ["Original candidate differs"], source_field_keys: ["interest_rate"],
        mapping_method: "direct", sources: [source] } }, sources: [source] }
    const payload = { visible_document_codes: ["DD"],
      authorized_evidence: { documents: [doc, { doc_code: "PAY", fields: { account: "private-other-account" } }] } }
    const original = JSON.stringify(payload)
    const prepared = prepareBusinessEvidence(payload)
    expect(businessInputInfo(payload, prepared).model_input_delivery).toBe("catalog")
    const prompt = businessPrompt("rule_review", payload, "schema", prepared)
    expect(prompt).toContain("needs_review")
    expect(prompt).toContain("Selection mark is ambiguous")
    expect(prompt).toContain("Check the original rate checkbox")
    expect(prompt).toContain("1Y LPR plus 3%")
    expect(prompt).toContain("Original candidate differs")
    expect(prompt).not.toContain("private-other-account")
    expect(prompt).not.toContain("Z".repeat(1000))
    expect(queryBusinessEvidence(prepared, { doc_code: "DD", query: "ambiguous rate" }).evidence[0].source).toEqual(source)
    expect(JSON.stringify(payload)).toBe(original)
  })

  test("batch prompt is scoped while authorized queries and zero-hit receipts remain complete", () => {
    const local = { page: 1, text: "Drawdown instruction synthetic date" }
    const other = { page: 2, text: "Payment instruction private synthetic marker" }
    const payload = { task_id: 1, task_version: "version-one",
      documents: [{ doc_code: "DD", sources: [local] }],
      authorized_evidence: { documents: [
        { doc_code: "DD", sources: [local] }, { doc_code: "PAY", sources: [other] },
      ] } }
    const prepared = prepareBusinessEvidence(payload)
    const prompt = businessPrompt("rule_review", payload, "schema", prepared)
    const changed = { ...payload, task_version: "version-two",
      authorized_evidence: { documents: [
        { doc_code: "DD", sources: [local] },
        { doc_code: "PAY", sources: [{ ...other, text: "Unrelated replacement evidence" }] },
      ] } }
    expect(businessPrompt("rule_review", changed, "schema")).toBe(prompt)
    expect(businessInputInfo(changed).input_sha256).not.toBe(businessInputInfo(payload).input_sha256)
    const longSource = { page: 1, text: "Synthetic local source " + "X".repeat(130_000) }
    const catalog = { ...payload, documents: [{ doc_code: "DD", sources: [longSource] }],
      authorized_evidence: { documents: [{ doc_code: "DD", sources: [longSource] },
        { doc_code: "PAY", sources: [other] }] } }
    const catalogChanged = { ...catalog, task_version: "version-two",
      authorized_evidence: { documents: [{ doc_code: "DD", sources: [longSource] },
        { doc_code: "PAY", sources: [{ ...other, text: "Unrelated replacement evidence" }] }] } }
    expect(businessInputInfo(catalog).model_input_delivery).toBe("catalog")
    expect(businessPrompt("rule_review", catalogChanged, "schema"))
      .toBe(businessPrompt("rule_review", catalog, "schema"))
    expect(prompt).toContain("Drawdown instruction synthetic date")
    expect(prompt).not.toContain("Payment instruction private synthetic marker")
    expect(JSON.stringify(businessEvidenceCatalog(payload, prepared))).not.toContain("PAY")
    const missed = queryBusinessEvidence(prepared, { doc_code: "PAY", query: "missing marker" })
    expect(missed.match_count).toBe(0)
    const found = queryBusinessEvidence(prepared, { doc_code: "PAY", query: "private synthetic" })
    expect(found.evidence[0].source).toEqual(other)
    expect(prepared.query_receipts.map(item => item.match_count)).toEqual([0, 1])
    expect(prepared.query_receipts[0].input).toEqual({ doc_code: "PAY", query: "missing marker" })
    expect(prepared.query_receipts[0].result_sha256).not.toBe(prepared.query_receipts[1].result_sha256)
    expect(businessInputInfo(payload, prepared).evidence_query_receipts).toHaveLength(2)
  })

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
