import { expect, test } from "bun:test"
import { readFileSync, writeFileSync } from "node:fs"
import { createHash } from "node:crypto"
import { runInNewContext } from "node:vm"
import { visibleBusinessPayload, prepareBusinessEvidence, queryBusinessEvidence, createExternalReceipts } from "./business-evidence"
import { businessEvidenceCatalog } from "./business-evidence"
import { businessPrompt, readBusinessEvidence } from "./business-mode"

const source = readFileSync(new URL("./index.ts", import.meta.url), "utf8")
const transpiler = new Bun.Transpiler({ loader: "ts" })
const fragment = (start: string, end: string) => {
  const first = source.indexOf(start), last = source.indexOf(end, first)
  if (first < 0 || last < 0) throw Error("Actual runtime function missing")
  return transpiler.transformSync(source.slice(first, last))
}
const maxBodyBytes = Number(source.match(/const MAX_BODY_BYTES = ([\d_]+)/)![1]!.replaceAll("_", ""))
const docs = [
  { doc_code: "SYNTH-DD", doc_id: 1, type_code: "DD", sources: [{ page: 1, text: "synthetic visible drawdown source" }] },
  { doc_code: "SYNTH-PAY", doc_id: 2, type_code: "PAY", sources: [{ page: 2, text: "synthetic hidden authorized payment source" }] },
]
const payload = (codes: unknown = ["SYNTH-DD"]) => ({ task_id: 1, task_version: "synthetic-version",
  document_index: docs.map(({ doc_code, doc_id, type_code }) => ({ doc_code, doc_id, type_code })),
  items: [{ id: "SYNTH-RULE", rule_result: { dependencies: [] } }],
  visible_document_codes: codes, authorized_evidence: { documents: docs } })

function envelope(business_payload: Record<string, unknown>, instructions = "synthetic instruction") {
  return { assistant_protocol: 2, mode: "business", operation: "rule_review",
    business_request_id: "1234567890abcdef1234567890abcdef", model: "deepseek-v4.1-flash",
    message: "Execute authorized business analysis", instructions, conversation: [], evidence: [], business_payload }
}

function parse(input: unknown) {
  return runInNewContext(fragment("function parseRun(", "async function readLimitedBody(") + "\nparseRun(input)", {
    input, ASSISTANT_PROTOCOL: 2, MAX_CONVERSATION_ITEMS: 12, MAX_EVIDENCE_ITEMS: 20,
    MAX_CONVERSATION_TEXT: 4000, MAX_EVIDENCE_TEXT: 4000, APPROVED_MODELS: ["deepseek-v4.1-flash"],
    prepareBusinessEvidence, createExternalReceipts,
  })
}

async function admittedBody(text: string) {
  // Request only wraps an in-memory stream; this never sends HTTP.
  return await runInNewContext(fragment("async function readLimitedBody(", "function runtimePlugin(")
    + "\nreadLimitedBody(request)", { request: new Request("https://synthetic.invalid/runs", { method: "POST", body: text }),
    MAX_BODY_BYTES: maxBodyBytes, TextDecoder, Uint8Array })
}

async function evidenceTool(inputPayload: Record<string, unknown>, input: Record<string, unknown>) {
  const tools: any[] = []
  const run = parse(envelope(inputPayload))
  const plugin = runInNewContext(fragment("function runtimePlugin(", "function getHost()") + "\nruntimePlugin()", {
    Plugin: { define: (definition: unknown) => definition }, activeRuns: new Map([["synthetic-session", run]]),
    BUSINESS_RESULT_TOOL: "submit_business_review_result", businessResultSchema: {},
    WORKSPACE_TOOL: "file_workspace", workspaceInput: {}, EVIDENCE_TOOL: "read_authorized_evidence", RAG_TOOL: "rag_search", PUBLIC_FX_TOOL: "read_public_fx_reference",
    queryBusinessEvidence, readBusinessEvidence,
    resolve: (directory: string) => directory,
  })
  await plugin.setup({ location: { directory: 'synthetic-location' }, tool: { list: async () => [], hook: async () => ({}), transform: async (fn: any) => fn({ add: (tool: any) => tools.push(tool) }) } })
  const result = await tools.find(tool => tool.name === "read_authorized_evidence").execute(input,
    { sessionID: "synthetic-session", id: "synthetic-call" })
  return { result: JSON.parse(result.content), run }
}

test("codes reconstruct visible documents from the exact authorized originals, without mutating the grant", () => {
  const input = payload(["SYNTH-PAY", "SYNTH-DD"])
  const before = JSON.stringify(input)
  const visible = visibleBusinessPayload(input)
  expect(visible.documents).toEqual([docs[1], docs[0]])
  expect((visible.documents as unknown[])[0]).toBe(docs[1])
  expect(visible).not.toHaveProperty("authorized_evidence")
  expect(visible).not.toHaveProperty("task_version")
  expect(visible).not.toHaveProperty("visible_document_codes")
  expect(JSON.stringify(input)).toBe(before)
  const run = parse(envelope(input))
  expect(run.business_payload).toBe(input)
  expect(run.business_payload.authorized_evidence.documents).toBe(docs)
})

test("new selected-code prompts match legacy scoped prompts and do not inline hidden authorized sources", () => {
  const compact = payload()
  const { visible_document_codes: _, ...rest } = compact
  const legacy = { ...rest, documents: [docs[0]] }
  const prepared = prepareBusinessEvidence(compact)
  expect(prepared.view).toEqual(prepareBusinessEvidence(legacy).view)
  expect(businessPrompt("rule_review", compact, "schema")).toBe(businessPrompt("rule_review", legacy, "schema"))
  const prompt = businessPrompt("rule_review", compact, "schema")
  expect(prompt).toContain(docs[0]!.sources[0]!.text)
  expect(prompt).not.toContain(docs[1]!.sources[0]!.text)
  expect(prepared.entries).toHaveLength(2)
  expect(prepared.visible_directory.every(entry => entry.doc_code === "SYNTH-DD")).toBe(true)
})

test("empty dependencies can send zero visible codes, retain the initial directory, and query the authorized whole case", async () => {
  const input = payload([])
  const prepared = prepareBusinessEvidence(input)
  expect(visibleBusinessPayload(input).documents).toEqual([])
  expect(prepared.visible_directory).toEqual([])
  const prompt = businessPrompt("rule_review", input, "schema")
  expect(prompt).toContain('"document_index":')
  expect(prompt).toContain("SYNTH-DD")
  expect(prompt).toContain("SYNTH-PAY")
  expect(prompt).not.toContain(docs[0]!.sources[0]!.text)
  expect(prompt).not.toContain(docs[1]!.sources[0]!.text)
  expect(businessEvidenceCatalog(input, prepared).documents).toEqual([])
  const { result, run } = await evidenceTool(input, { query: "payment source", doc_code: "SYNTH-PAY" })
  expect(result.evidence[0].source).toEqual(docs[1]!.sources[0])
  expect(run.business_evidence.query_receipts[0].input.doc_code).toBe("SYNTH-PAY")
  expect(run.evidence_reads[0].source_refs).toHaveLength(1)
  const raw = await evidenceTool(input, { query: "", offset: 0 })
  expect(JSON.parse(raw.result.text).authorized_evidence.documents).toEqual(docs)
})

test("catalog delivery also stays scoped with long selected originals and retains the case directory", () => {
  const longDoc = { ...docs[0]!, sources: [{ page: 1, text: "synthetic selected " + "中".repeat(140_000) }] }
  const input = { ...payload(), authorized_evidence: { documents: [longDoc, docs[1]] } }
  const prepared = prepareBusinessEvidence(input)
  const prompt = businessPrompt("rule_review", input, "schema", prepared)
  expect(prompt).toContain("材料与证据目录")
  expect(prompt).toContain('"document_index":')
  expect(prompt).not.toContain("中".repeat(1000))
  expect(prompt).not.toContain(docs[1]!.sources[0]!.text)
  expect(businessEvidenceCatalog(input, prepared).documents.map(doc => doc.doc_code)).toEqual(["SYNTH-DD"])
})

test("unknown, invalid and duplicate selection codes fail closed in the actual parseRun", () => {
  for (const codes of [["UNKNOWN"], ["SYNTH-DD", "UNKNOWN"], ["SYNTH-DD", "SYNTH-DD"], [""], [7], "SYNTH-DD", null, undefined]) {
    expect(() => parse(envelope({ ...payload(), visible_document_codes: codes }))).toThrow()
  }
})

test("new codes require one unambiguous authorized document set and cannot be mixed with legacy bodies", () => {
  for (const input of [
    { ...payload(), authorized_evidence: undefined },
    { ...payload(), authorized_evidence: { documents: null } },
    { ...payload(), authorized_evidence: { documents: [...docs, docs[0]] } },
    { ...payload(), authorized_evidence: { documents: [{ sources: [] }] } },
    { ...payload(), authorized_evidence: { documents: [null] } },
    { ...payload(), documents: [] },
    { ...payload(), documents: [docs[1]] },
  ]) expect(() => parse(envelope(input))).toThrow()
})

test("legacy payload.documents without a code list retains both inline and sidecar behavior", () => {
  const original = { documents: docs, items: [{ id: "legacy" }] }
  expect(visibleBusinessPayload(original)).toBe(original)
  expect(parse(envelope(original)).business_evidence.entries).toHaveLength(2)
  const scoped = { ...original, documents: [docs[0]], authorized_evidence: { documents: docs } }
  expect(visibleBusinessPayload(scoped)).toEqual({ documents: [docs[0]], items: [{ id: "legacy" }] })
  expect(queryBusinessEvidence(prepareBusinessEvidence(scoped), { query: "payment", doc_code: "SYNTH-PAY" }).match_count).toBe(1)
})

test("the actual request stream limit counts UTF-8 bytes at the bounded 8 MB boundary", async () => {
  expect(maxBodyBytes).toBe(8_000_000)
  const exact = "中".repeat(Math.floor(maxBodyBytes / 3)) + "x".repeat(maxBodyBytes % 3)
  expect(Buffer.byteLength(exact, "utf8")).toBe(maxBodyBytes)
  expect(await admittedBody(exact)).toBe(exact)
  expect(await admittedBody(exact + "x")).toBeNull()
})

test("the two run17 rejected batch sizes admit complete synthetic UTF-8 envelopes", async () => {
  // Only measured byte counts are reused; no private originals or answers.
  for (const size of [4_018_267, 4_018_364]) {
    const input = envelope({ ...payload(), synthetic_padding: "" })
    const available = size - Buffer.byteLength(JSON.stringify(input), "utf8")
    input.business_payload.synthetic_padding = "中".repeat(Math.floor(available / 3)) + "x".repeat(available % 3)
    const body = JSON.stringify(input)
    expect(Buffer.byteLength(body, "utf8")).toBe(size)
    const admitted = await admittedBody(body)
    expect(admitted).toBe(body)
    expect(parse(JSON.parse(admitted!)).business_evidence.entries.length).toBeGreaterThan(0)
  }
})

test("oversize requests return 413 before starting an SDK host or model", async () => {
  let hosts = 0
  for (const request of [
    new Request("https://synthetic.invalid/runs", { method: "POST", headers: { "content-length": String(maxBodyBytes + 1) }, body: "x" }),
    new Request("https://synthetic.invalid/runs", { method: "POST", body: "x".repeat(maxBodyBytes + 1) }),
  ]) {
    const response = await runInNewContext(fragment("async function handleRun(", "\nworkspace =") + "\nhandleRun(request)", {
      request, Response, TextDecoder, Uint8Array, MAX_BODY_BYTES: maxBodyBytes,
      validToken: () => true, configured: () => true,
      readLimitedBody: (input: Request) => runInNewContext(fragment("async function readLimitedBody(", "function runtimePlugin(")
        + "\nreadLimitedBody(request)", { request: input, MAX_BODY_BYTES: maxBodyBytes, TextDecoder, Uint8Array }),
      getHost: () => { hosts++; throw Error("Oversize input must not start a host") },
    })
    expect(response.status).toBe(413)
    expect(await response.json()).toEqual({ detail: "Request is too large" })
  }
  expect(hosts).toBe(0)
})

if (process.env.HBCN_R24_PRIVATE_REQUEST && process.env.HBCN_R24_SIZING_CONTEXT && process.env.HBCN_R24_SIZE_RECEIPT) {
  test("saved real R24S07 seven-document request fits the bounded byte limit after deduplicating the wire contract", async () => {
    // Private authorized originals stay outside this repository and never print.
    const raw = readFileSync(process.env.HBCN_R24_PRIVATE_REQUEST!, "utf8")
    const saved = JSON.parse(raw)
    const context = JSON.parse(readFileSync(process.env.HBCN_R24_SIZING_CONTEXT!, "utf8"))
    const state = typeof saved.request.state === "string" ? JSON.parse(saved.request.state) : saved.request.state
    const originals = saved.request.authorized_documents
    expect(originals.length).toBe(7)
    expect(saved.request.questions.map((q: any) => q.id)).toEqual(["R24S07"])
    const oldPayload = { ...state, authorized_evidence: { documents: originals } }
    const { documents: repeatedDocuments, ...base } = state
    const codes = repeatedDocuments.map((doc: any) => doc.doc_code)
    const newPayload = { ...base, visible_document_codes: codes, authorized_evidence: { documents: originals } }
    const emptyPayload = { ...newPayload, visible_document_codes: [] }
    const oldBody = JSON.stringify(envelope(oldPayload, context.instructions))
    const newBody = JSON.stringify(envelope(newPayload, context.instructions))
    const emptyBody = JSON.stringify(envelope(emptyPayload, context.instructions))
    const sizes = { duplicated: Buffer.byteLength(oldBody, "utf8"), selected_codes: Buffer.byteLength(newBody, "utf8"),
      empty_visible_codes: Buffer.byteLength(emptyBody, "utf8") }
    expect(sizes).toEqual(context.python_httpx_utf8_bytes)
    expect(sizes.duplicated).toBeGreaterThan(sizes.selected_codes)
    expect(sizes.selected_codes).toBeLessThan(maxBodyBytes)
    expect(sizes.empty_visible_codes).toBeLessThan(maxBodyBytes)
    expect((await admittedBody(oldBody)) === null).toBe(sizes.duplicated > maxBodyBytes)
    expect(parse(JSON.parse((await admittedBody(newBody))!)).business_evidence.entries.length).toBeGreaterThan(0)
    const emptyRun = parse(JSON.parse((await admittedBody(emptyBody))!))
    const emptyView = emptyRun.business_evidence.view.input ?? emptyRun.business_evidence.view
    expect(emptyView.documents.length).toBe(0)
    expect(emptyView.document_index.length).toBe(7)
    expect(emptyRun.business_evidence.entries.length).toBeGreaterThan(0)
    const receipt = { source: "saved real R24S07 request, local bytes/stream/parse only", real_service_calls: 0,
      document_count: originals.length, rule_ids: ["R24S07"], max_body_bytes: maxBodyBytes, utf8_bytes: sizes,
      saved_snapshot_sha256: createHash("sha256").update(raw).digest("hex"),
      adapter_source_sha256: context.adapter_source_sha256,
      sender_serialization: `Python HTTPX ${context.httpx_version} Request.content, locally constructed without sending`,
      body_sha256: Object.fromEntries(Object.entries({ duplicated: oldBody, selected_codes: newBody, empty_visible_codes: emptyBody })
        .map(([key, value]) => [key, createHash("sha256").update(value, "utf8").digest("hex")])),
      assertions: { original_rejected_by_stream_limit: sizes.duplicated > maxBodyBytes, compact_accepted: true, empty_visible_accepted: true,
        first_directory_document_count: 7, authorized_sources_available: true } }
    writeFileSync(process.env.HBCN_R24_SIZE_RECEIPT!, JSON.stringify(receipt, null, 2))
    process.stdout.write(`Saved R24S07 UTF-8 bytes: ${JSON.stringify(sizes)}; limit=${maxBodyBytes}\n`)
  })
}
