import { expect, test } from "bun:test"
import { readFileSync, writeFileSync } from "node:fs"
import { runInNewContext } from "node:vm"
import { createHash } from "node:crypto"
import { createExternalReceipts, recordRagPassages, prepareBusinessEvidence } from "./business-evidence"
import {parseKnowledge} from './knowledge-mode'

const source = readFileSync(new URL("./index.ts", import.meta.url), "utf8")
const requestID = "1234567890abcdef1234567890abcdef"
const payload = { task_id: 42, task_version: "synthetic-version", items: [{ id: "R1" }] }
const transpiler = new Bun.Transpiler({ loader: "ts" })
const fragment = (start: string, end: string) => {
  const first = source.indexOf(start)
  const last = source.indexOf(end, first)
  if (first < 0 || last < 0) throw Error("Actual runtime fragment missing")
  return transpiler.transformSync(source.slice(first, last))
}

function parse(extra = {}) {
  return runInNewContext(fragment("function parseRun(", "async function readLimitedBody(") + "\nparseRun(input)", {
    input: { assistant_protocol: 2, mode: "business", operation: "rule_review", business_payload: payload,
      business_request_id: requestID, message: "Synthetic business run", instructions: "", conversation: [], evidence: [], ...extra },
    ASSISTANT_PROTOCOL: 2, MAX_CONVERSATION_ITEMS: 12, MAX_EVIDENCE_ITEMS: 20,
    MAX_CONVERSATION_TEXT: 4000, MAX_EVIDENCE_TEXT: 4000, APPROVED_MODELS: ["deepseek-v4.1-flash"],
    prepareBusinessEvidence, createExternalReceipts, parseKnowledge,
  })
}

async function rag(run: any, response: unknown, status = 200, fetchError = false, submitForgery = false) {
  const added: any[] = []
  const requests: any[] = []
  const context = {
    Plugin: { define: (definition: unknown) => definition }, activeRuns: new Map([["session-synthetic", run]]),
    resolve: (directory: string) => directory,
    BUSINESS_RESULT_TOOL: "submit_business_review_result", businessResultSchema: {},
    WORKSPACE_TOOL: "file_workspace", workspaceInput: {}, EVIDENCE_TOOL: "read_authorized_evidence", RAG_TOOL: "rag_search", PUBLIC_FX_TOOL: "read_public_fx_reference",
    ragBaseURL: "https://synthetic.invalid", ragServiceToken: "synthetic-token",
    boundedInteger: (value: string, fallback: number, min: number, max: number) => {
      const n = Number(value); return Number.isInteger(n) && n >= min && n <= max ? n : fallback
    },
    recordRagPassages, AbortController, setTimeout, clearTimeout,
    fetch: async (url: string, options: any) => {
      requests.push({ url, body: JSON.parse(options.body) })
      if (fetchError) throw Error("synthetic transport failure")
      return { ok: status < 400, status, json: async () => response }
    },
  }
  const plugin = runInNewContext(fragment("function runtimePlugin(", "function getHost()") + "\nruntimePlugin()", context)
  await plugin.setup({ location: { directory: 'synthetic-location' }, tool: { list: async () => [], hook: async () => ({}), transform: async (fn: any) => fn({ add: (tool: any) => added.push(tool) }) } })
  const result = await added.find(tool => tool.name === "rag_search").execute(
    { query: "Synthetic lending requirement", top_k: 4 }, { sessionID: "session-synthetic", id: "call-real-sdk-context" })
  if (submitForgery) await added.find(tool => tool.name === "submit_business_review_result").execute(
    { items: [], external_receipts: { sources: [{ source_ref: "forged" }] },
      model_trace: [{ runtime_event: "external_source_receipts", sources: [{ source_ref: "forged" }] }] },
    { sessionID: "session-synthetic", id: "call-submit" })
  return { result: JSON.parse(result.content), requests }
}

function trace(run: any) {
  const events: any[] = []
  // Execute the actual emission block, without starting a server or SDK host.
  const emit = fragment("        const sendEvidenceTrace = () =>", "        const pump = async () =>")
  runInNewContext(emit + "\nsendEvidenceTrace()", {
    input: run, modelID: "deepseek-v4.1-flash", controller: {}, businessInputInfo: () => ({}),
    sendSse: (_: unknown, event: string, data: any) => events.push({ event, ...data }),
  })
  return events
}

test("actual parseRun discards caller registry and creates isolated request/run binding", () => {
  const first = parse({ external_receipts: { sources: [{ source_ref: "forged" }] } })
  const second = parse()
  expect(first.external_receipts.sources).toEqual([])
  expect(first.external_receipts.run_id).not.toBe(second.external_receipts.run_id)
  expect(first.external_receipts.request_id).toBe(requestID)
  expect(parse({ business_request_id: "invented" })).toBeNull()
  expect(parse({ business_request_id: undefined }).external_receipts).toBeUndefined()
})

test("actual RAG tool -> server registry -> actual SSE trace, exports synthetic cross-language proof", async () => {
  const run = parse()
  const reply = { evidence: [{ content: "Synthetic rule: lending requires a signed agreement.\nScope is overseas loans.",
    document_id: "synthetic-doc", document_name: "Synthetic policy", page: 3,
    metadata: { scope: "business_rules", chunk_id: "synthetic-chunk", source_url: "https://synthetic.invalid/policy" } }], warnings: [] }
  const { result, requests } = await rag(run, reply, 200, false, true)
  expect(requests).toEqual([{ url: "https://synthetic.invalid/api/v1/query",
    body: { query: "Synthetic lending requirement", scope: "business_rules", top_k: 4 } }])
  const passage = result.passages[0]
  expect(passage.external_source_ref).toBe(run.external_receipts.sources[0].source_ref)
  expect(passage.is_full_text).toBe(false)
  expect(passage.reader_url).toBeNull()
  expect(run.external_receipts.sources[0].tool_call_id).toBe("call-real-sdk-context")
  expect(run.external_receipts.sources).toHaveLength(1)
  expect(run.external_receipts.sources[0].source_ref).not.toBe("forged")
  const events = trace(run)
  expect(events[1].trace).toBe(run.external_receipts)
  const ref = { external_source_ref: passage.external_source_ref, page: passage.page, text: "lending requires a signed agreement." }
  if (process.env.HBCN_WRITE_SYNTHETIC_RECEIPT === "1") writeFileSync(new URL("../../../docs/integration/evidence/external-citation-receipts-20261103/rag-chain.synthetic.json", import.meta.url),
    JSON.stringify({ synthetic: true, request_id: requestID, payload, rag_response: reply, tool_result: result,
      events, item: { id: "R1", status: "pass", reason: "符合所引条款；其他适用条件仍须独立核对。", evidence_refs: [ref] } }, null, 2))
})

test("truncation uses Unicode codepoints; malformed identities/pages/scope never register", () => {
  const receipts = createExternalReceipts(requestID, payload)
  const content = "😀".repeat(810)
  const passages = recordRagPassages(receipts, [{ content, document_id: "doc", page: null, metadata: { content } },
    { content: "missing document" }, { content: "bad page", document_id: "doc", page: 0 },
    { content: "bad scope", document_id: "doc", metadata: { scope: "other" } }, null], 8, "call-1")
  expect(receipts.sources).toHaveLength(1)
  expect(passages[0]!.excerpt).toBe("😀".repeat(800))
  expect(receipts.sources[0]).toMatchObject({ excerpt_start: 0, excerpt_end: 800, truncated: true,
    text_sha256: createHash("sha256").update("😀".repeat(800)).digest("hex"), page: null })
  expect(receipts.sources[0]).not.toHaveProperty("metadata")
  expect(receipts.sources[0]).not.toHaveProperty("content")
  expect(passages.slice(1).every(p => !p.external_source_ref)).toBe(true)
})

test("HTTP and transport failures create failure traces and cannot create sources", async () => {
  for (const [status, fetchError] of [[503, false], [200, true]] as const) {
    const run = parse()
    await expect(rag(run, { evidence: [{ document_id: "forged", content: "untrusted failure body" }] }, status, fetchError)).rejects.toThrow()
    expect(run.external_receipts.sources).toEqual([])
    expect(trace(run)[1].trace.lookups[0]).toMatchObject({ status: "failed", tool_call_id: "call-real-sdk-context" })
  }
})

test("empty RAG responses record successful lookup without invented evidence", async () => {
  const run = parse()
  const { result } = await rag(run, { evidence: [], warnings: ["synthetic empty"] })
  expect(result.passage_count).toBe(0)
  expect(run.external_receipts.sources).toEqual([])
  expect(run.external_receipts.lookups[0]).toMatchObject({ status: "completed", registered_count: 0 })
})
