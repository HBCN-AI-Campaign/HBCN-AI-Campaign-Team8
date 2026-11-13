import { expect, test } from "bun:test"
import { createHash } from "node:crypto"
import { readFileSync, writeFileSync } from "node:fs"
import { runInNewContext } from "node:vm"
import contract from "../../rag-service/app/contracts/pkulaw-law-search.json"
import { createExternalReceipts } from "./business-evidence"
import { attachPkulawReceipt, type PkulawHookEvent } from "./pkulaw-evidence"

const search = "pkulaw-law-search_search_article", get = "pkulaw-law-search_get_article"
const query = "Synthetic public-policy query; no client data"
const requestID = "1234567890abcdef1234567890abcdef"
const payload = { task_id: 42, task_version: "synthetic-version", items: [{ id: "R1" }] }
// Synthetic values follow the reviewed contract, not a live provider response.
const record = (extra = {}) => ({ gid: "synthetic-gid", title: "Synthetic statute, not real law",
  article: "Synthetic article: verify the signed agreement.\n  😀 Preserve whitespace.\r\n",
  doc_no: "SYNTHETIC-NO", timeliness: "synthetic/unverified", effectiveness: "synthetic/unverified",
  issue_department: "synthetic department", issue_date: "synthetic date", implementation_date: "synthetic date",
  lib: "synthetic", url: "https://pkulaw.com/synthetic-not-a-real-statute", ...extra })
const receipt = () => createExternalReceipts(requestID, payload)
const completed = (tool = search, output: unknown = { result: [record()] }, id = "synthetic-call"): PkulawHookEvent & { input: Record<string, string> } => ({
  tool, sessionID: "synthetic-session", id, status: "completed",
  input: tool === get ? { title: record().title, number: "synthetic article number" } : { text: query },
  result: { output, content: [{ type: "text", text: JSON.stringify(output) }], metadata: { synthetic: true } },
})
const annotation = (event: PkulawHookEvent) => {
  if (event.status !== "completed" || !Array.isArray(event.result.content)) throw Error("Missing receipt content")
  return JSON.parse((event.result.content.at(-1) as { text: string }).text).external_source_receipts
}

test("reviewed contract -> actual SDK hook -> model-visible receipt -> actual SSE trace", async () => {
  expect(Object.keys(record()).sort()).toEqual([...contract.tools.get_article.outputSchema.required].sort())
  const source = readFileSync(new URL("./index.ts", import.meta.url), "utf8")
  const fragment = (start: string, end: string) => {
    const first = source.indexOf(start), last = source.indexOf(end, first)
    if (first < 0 || last < 0) throw Error("Missing actual runtime fragment")
    return new Bun.Transpiler({ loader: "ts" }).transformSync(source.slice(first, last))
  }
  const receipts = receipt()
  const run: any = { mode: "business", operation: "rule_review", external_receipts: receipts, business_payload: payload }
  const runs = new Map([["synthetic-session", run], ["chat-session", { mode: "chat" }]])
  const hooks: any[] = [], tools: any[] = []
  const plugin = runInNewContext(fragment("function runtimePlugin(", "function getHost()") + "\nruntimePlugin()", {
    Plugin: { define: (value: unknown) => value }, activeRuns: runs, attachPkulawReceipt,
    BUSINESS_RESULT_TOOL: "submit_business_review_result", businessResultSchema: {}, WORKSPACE_TOOL: "file_workspace", workspaceInput: {},
    EVIDENCE_TOOL: "read_authorized_evidence", RAG_TOOL: "rag_search", PUBLIC_FX_TOOL: "read_public_fx_reference",
    resolve: (directory: string) => directory,
  })
  await plugin.setup({ location: { directory: 'synthetic-location' }, tool: {
    list: async () => [],
    hook: async (name: string, fn: unknown) => { hooks.push({ name, fn }) },
    transform: async (fn: any) => fn({ add: (tool: unknown) => tools.push(tool) }),
  } })
  expect(hooks.map(hook => hook.name)).toEqual(["execute.after"])
  const event = completed()
  await hooks[0].fn(event)
  expect(receipts.sources).toHaveLength(1)
  expect(annotation(event).sources[0]).toMatchObject({ external_source_ref: receipts.sources[0].source_ref, excerpt: record().article })
  const ignored = completed()
  ignored.sessionID = "chat-session"
  await hooks[0].fn(ignored)
  expect((ignored as any).result.content).toHaveLength(1)
  ignored.sessionID = "unknown-session"
  await hooks[0].fn(ignored)
  expect((ignored as any).result.content).toHaveLength(1)
  const events: any[] = []
  runInNewContext(fragment("        const sendEvidenceTrace = () =>", "        const pump = async () =>") + "\nsendEvidenceTrace()", {
    input: run, modelID: "synthetic-model", businessInputInfo: () => ({}), controller: {},
    sendSse: (_: unknown, event: string, data: unknown) => events.push({ event, ...(data as object) }),
  })
  expect(events[1].trace).toBe(receipts)
  const failed: PkulawHookEvent = { tool: get, sessionID: "synthetic-session", id: "synthetic-failure", status: "error" }
  await hooks[0].fn(failed)
  expect(receipts.lookups.at(-1)).toMatchObject({ status: "failed", reason: "pkulaw_tool_error" })
  await tools.find(tool => tool.name === "submit_business_review_result").execute({ items: [
    { id: "R1", status: "needs_review" }, { id: "R2", status: "pass", reason: "Synthetic independent material check" },
  ] }, { sessionID: "synthetic-session" })
  expect(run.business_result.items).toHaveLength(2)
  if (process.env.HBCN_WRITE_PKULAW_SYNTHETIC_RECEIPT === "1") writeFileSync(new URL("./fixtures/pkulaw-chain.synthetic.json", import.meta.url),
    JSON.stringify({ synthetic: true, fixture_basis: "existing reviewed PKULaw JSON contract; invented content, no live calls",
      request_id: requestID, query: event.input.text, payload,
      tool_input: event.input,
      tool_event: { tool: event.tool, sessionID: event.sessionID, id: event.id, status: event.status, input: event.input },
      provider_result: { result: [record()] }, tool_result: (event as any).result,
      events, item: { id: "R1", status: "needs_review", reason: "Synthetic citation does not establish applicability.",
        evidence_refs: [{ external_source_ref: receipts.sources[0].source_ref, page: null, text: record().article }] } }, null, 2))
})

test("both exact tool names preserve provider output/content/metadata and Unicode article beyond 800", () => {
  for (const tool of [search, get]) {
    const article = " 😀\r\n".repeat(300)
    const row = record({ article })
    const event = completed(tool, tool === search ? { result: [row] } : row)
    const original = event.status === "completed" ? { ...event.result } : undefined
    const receipts = receipt()
    attachPkulawReceipt(receipts, event)
    expect((event as any).result.output).toBe(original!.output)
    expect((event as any).result.metadata).toBe(original!.metadata)
    expect((event as any).result.content[0]).toBe((original!.content as any)[0])
    const registered = receipts.sources[0]
    expect(registered).toMatchObject({ source_type: "pkulaw", scope: "law", page: null,
      document_id: "pkulaw:synthetic-gid", document: row.title, excerpt: article,
      content_scope: "excerpt", is_full_text: false, excerpt_start: 0, excerpt_end: Array.from(article).length,
      range_unit: "unicode_codepoints", truncated: false,
      text_sha256: createHash("sha256").update(article).digest("hex"), source_url: row.url, reader_url: row.url })
    expect(registered.provider_metadata).not.toHaveProperty("article")
    expect(registered.provider_metadata).not.toHaveProperty("url")
    expect(registered.provider_metadata).toMatchObject({ gid: row.gid, timeliness: row.timeliness })
    expect(annotation(event).sources[0].excerpt).toBe(article)
  }
})

test("repeated hook events reuse source and lookup; same call ID on another tool stays distinct", () => {
  const receipts = receipt(), event = completed()
  attachPkulawReceipt(receipts, event)
  attachPkulawReceipt(receipts, event)
  expect(receipts.sources).toHaveLength(1)
  expect(receipts.lookups).toHaveLength(1)
  expect((event as any).result.content).toHaveLength(2)
  const replay = completed(search, { result: [record({ article: "changed replay must not replace original" })] })
  attachPkulawReceipt(receipts, replay)
  expect(annotation(replay).sources[0].excerpt).toBe(record().article)
  expect(receipts.sources).toHaveLength(1)
  attachPkulawReceipt(receipts, completed(get, record()))
  expect(receipts.sources).toHaveLength(2)
  expect(receipts.lookups).toHaveLength(2)
  expect(receipts.sources[0].source_ref).not.toBe(receipts.sources[1].source_ref)
})

test("contract allows actual SDK structured output, JSON output or single JSON text; no prose scraping", () => {
  for (const result of [
    { output: { result: [record()] } },
    { output: JSON.stringify({ result: [record()] }) },
    { content: [{ type: "text", text: JSON.stringify({ result: [record()] }) }] },
  ]) {
    const receipts = receipt(), event = { ...completed(), result } as PkulawHookEvent
    attachPkulawReceipt(receipts, event)
    expect(receipts.sources).toHaveLength(1)
    expect(annotation(event).sources).toHaveLength(1)
    expect((event as any).result.content).toHaveLength(2)
  }
})

test("metadata only, empty results, missing identity and malformed contracts stay unregistered", () => {
  const missing = record() as Record<string, unknown>
  delete missing.issue_date
  for (const [output, reason] of [
    [{ result: [] }, "pkulaw_empty_result"],
    [{ result: [record({ article: " \r\n" })] }, "pkulaw_no_body"],
    [{ result: [record({ gid: " " })] }, "pkulaw_missing_identity"],
    [{ result: [record({ title: "" })] }, "pkulaw_missing_identity"],
    [{ result: [missing] }, "pkulaw_contract_mismatch"],
    [{ result: [record({ timeliness: 123 })] }, "pkulaw_contract_mismatch"],
    [{ items: [record()] }, "pkulaw_contract_mismatch"],
    ["Prose claiming a source: " + JSON.stringify(record()), "pkulaw_contract_mismatch"],
  ] as const) {
    const receipts = receipt(), event = completed(search, output)
    attachPkulawReceipt(receipts, event)
    expect(receipts.sources).toHaveLength(0)
    expect(receipts.lookups[0]).toMatchObject({ status: "completed", registered_count: 0, reason })
    expect(annotation(event).sources).toEqual([])
  }
})

test("partial search keeps valid rows and records no-body gaps; tool errors never register text", () => {
  const receipts = receipt()
  attachPkulawReceipt(receipts, completed(search, { result: [record({ article: "" }), record()] }))
  expect(receipts.sources).toHaveLength(1)
  expect(receipts.lookups[0]).toMatchObject({ record_count: 2, registered_count: 1, no_body_count: 1 })
  const error = { tool: get, sessionID: "synthetic-session", id: "error", status: "error", result: { output: record() } } as const
  attachPkulawReceipt(receipts, error)
  attachPkulawReceipt(receipts, error)
  expect(receipts.sources).toHaveLength(1)
  expect(receipts.lookups).toHaveLength(2)
  expect(receipts.lookups[1]).toMatchObject({ status: "failed", reason: "pkulaw_tool_error" })
})

test("URL provenance never manufactures missing or invalid links", () => {
  for (const url of ["", "http://pkulaw.com/law", "https://pkulaw.com.evil.invalid/law", "https://user:password@pkulaw.com/law", "https://pkulaw.com:444/law"]) {
    const receipts = receipt()
    attachPkulawReceipt(receipts, completed(get, record({ url })))
    expect(receipts.sources[0]).toMatchObject({ source_url: null, reader_url: null })
  }
  const receipts = receipt(), url = "https://www.pkulaw.com:443/synthetic"
  attachPkulawReceipt(receipts, completed(get, record({ url })))
  expect(receipts.sources[0]).toMatchObject({ source_url: url, reader_url: url })
})

test("unrecognized tools and unknown SDK output cannot forge external source registration", () => {
  for (const tool of ["pkulaw-law-search_other", "search_article", "rag_search"]) {
    const receipts = receipt(), event = completed(tool)
    const before = JSON.stringify(event)
    attachPkulawReceipt(receipts, event)
    expect(receipts.sources).toEqual([])
    expect(receipts.lookups).toEqual([])
    expect(JSON.stringify(event)).toBe(before)
  }
  const receipts = receipt(), event = completed(search, { structuredContent: { result: [record()] } })
  attachPkulawReceipt(receipts, event)
  expect(receipts.sources).toEqual([])
  expect(receipts.lookups[0].reason).toBe("pkulaw_contract_mismatch")
})
