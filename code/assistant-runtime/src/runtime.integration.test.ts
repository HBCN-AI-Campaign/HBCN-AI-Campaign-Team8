import { describe, expect, test } from "bun:test"
import { cp, mkdtemp, readFile, readdir, rm, writeFile } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { PUBLIC_FX_TOOL } from './public-fx'

const toolName = "read_authorized_evidence"
const evidenceMarker = "AUTHORIZED_EVIDENCE_MARKER"
const resultTool = 'submit_business_review_result'
const receipt = { items: [{ id: 'receipt-rule', status: 'needs_review', confidence: null,
  reason: '提款指令引用2023-10-24授信函，但未提供该函，暂无法核对。', reminder: '补充对应授信函后复核。',
  review_issue: 'missing_evidence', risk_level: 'medium', risk_reason: 'Synthetic evidence gap',
  related_fields: [{ doc_id: 1, field_key: 'referenced_facility_letter_date' }],
  evidence_refs: [{ doc_code: 'SYNTHETIC-DRAW', page: 1, text: 'Full synthetic quotation dated October 24, 2023.', bbox: null }],
  subrule_results: [{ seq: 1, status: 'needs_review', reason: '缺少授信函。', evidence_refs: [] }] }] }

function chunks(payloads: unknown[]) {
  return new ReadableStream<Uint8Array>({
    start(controller) {
      const encoder = new TextEncoder()
      for (const payload of payloads) controller.enqueue(encoder.encode(`data: ${JSON.stringify(payload)}\n\n`))
      controller.enqueue(encoder.encode("data: [DONE]\n\n"))
      controller.close()
    },
  })
}

function responseChunk(delta: Record<string, unknown>, finishReason: string | null = null) {
  return {
    id: "chatcmpl-test",
    object: "chat.completion.chunk",
    created: 1,
    model: "test-model",
    choices: [{ index: 0, delta, finish_reason: finishReason }],
  }
}

describe("OpenCode assistant runtime", () => {
  test('SDK ended input retains failed submit text privately and discards successful input', async () => {
    const root = import.meta.dir.replace(/[\\/]src$/, '')
    const directory = await mkdtemp(join(tmpdir(), 'hbcn-sdk-input-ended-'))
    const rawDirectory = join(directory, 'raw')
    const diagnosticPath = join(directory, 'minimal.private.jsonl')
    const malformed = '{"items":[{"id":"receipt-rule","reason":"PRIVATE_RAW_原句😀","status":fail}]}'
    const invalid = '{"items":[{"id":"receipt-rule","reason":"PRIVATE_SCHEMA_VALUE","status":"invented"}]}'
    const probes = [
      { name: 'MALFORMED', raw: malformed, valid: false, errorType: 'tool.input-json', requestID: 'a'.repeat(32) },
      { name: 'INVALID_ARGUMENTS', raw: invalid, valid: true, errorType: 'tool.execution', requestID: 'b'.repeat(32) },
      { name: 'VALID', raw: JSON.stringify(receipt), valid: true, errorType: null, requestID: 'c'.repeat(32) },
    ]
    const providerRequests: unknown[] = []
    const observations: unknown[] = []
    const model = Bun.serve({ hostname: '127.0.0.1', port: 0, async fetch(request) {
      if (new URL(request.url).pathname !== '/v1/chat/completions') return new Response(null, { status: 404 })
      const body = await request.json() as { model?: string; messages?: Array<{ role?: string; content?: string }> }
      providerRequests.push(body)
      const text = JSON.stringify(body.messages)
      const probe = probes.find(value => text.includes(`RESULT_RECEIPT_PROBE ${value.name}`))!
      expect(probe).toBeDefined()
      if ((body.messages || []).some(message => message.role === 'tool')) return new Response(chunks([
        responseChunk({ content: 'Offline probe ended.' }, 'stop'),
      ]), { headers: { 'Content-Type': 'text/event-stream' } })
      return new Response(chunks([responseChunk({ tool_calls: [{ index: 0, id: 'call-ended-' + probe.name,
        type: 'function', function: { name: resultTool, arguments: probe.raw } }] }, 'tool_calls')]),
        { headers: { 'Content-Type': 'text/event-stream' } })
    } })
    const child = Bun.spawn([process.execPath, 'run', 'src/index.ts'], { cwd: root, env: {
      ...Bun.env, AI_API_KEY: 'test-hsbc-key', AI_BASE_URL: `http://127.0.0.1:${model.port}/v1`,
      AI_MODEL: 'deepseek-v4.1-flash', ASSISTANT_RUNTIME_TOKEN: 'runtime-test-token',
      ASSISTANT_RUNTIME_HOST: '127.0.0.1', ASSISTANT_RUNTIME_PORT: '0',
      ASSISTANT_RUNTIME_MAX_CONCURRENT_RUNS: '1', AI_REQUEST_TIMEOUT_MS: '10000',
      PKULAW_MCP_TOKEN: '', RAG_BASE_URL: '', RAG_SERVICE_TOKEN: '', NODE_PATH: '',
      ASSISTANT_TOOL_DIAGNOSTICS_PATH: diagnosticPath, ASSISTANT_TOOL_RAW_DIAGNOSTICS_DIR: rawDirectory,
    }, stdout: 'pipe', stderr: 'pipe' })
    let stdout = '', stderr = ''
    const output = (async () => { for await (const chunk of child.stdout) stdout += new TextDecoder().decode(chunk) })()
    const errors = (async () => { for await (const chunk of child.stderr) stderr += new TextDecoder().decode(chunk) })()
    try {
      const start = Date.now()
      let port: number | undefined
      while (Date.now() - start < 20_000 && !port) {
        port = Number(stdout.match(/listening on [^:]+:(\d+)/)?.[1]) || undefined
        if (!port) await Bun.sleep(100)
      }
      expect(port, `runtime did not start: ${stdout}\n${stderr}`).toBeDefined()
      for (const probe of probes) {
        const response = await fetch(`http://127.0.0.1:${port}/runs`, { method: 'POST',
          headers: { Authorization: 'Bearer runtime-test-token', 'Content-Type': 'application/json' },
          body: JSON.stringify({ assistant_protocol: 2, mode: 'business', operation: 'rule_review',
            business_request_id: probe.requestID, model: 'deepseek-v4.1-flash',
            message: 'Offline receipt probe', instructions: `RESULT_RECEIPT_PROBE ${probe.name}`,
            conversation: [], evidence: [], business_payload: { items: [{ id: 'receipt-rule' }] } }) })
        expect(response.status).toBe(200)
        const sse = await response.text()
        const events = sse.split(/\r?\n/).filter(line => line.startsWith('data:')).map(line => JSON.parse(line.slice(5)))
        const result = events.find(event => event.event === 'assistant_result')
        expect(result?.structured).toEqual(probe.errorType ? null : receipt)
        expect(sse).not.toMatch(/PRIVATE_RAW|PRIVATE_SCHEMA_VALUE/)
        const files = await readdir(rawDirectory)
        const summaries = await Promise.all(files.filter(name => name.endsWith('.summary.private.json'))
          .map(async name => ({ name, value: JSON.parse(await readFile(join(rawDirectory, name), 'utf8')) })))
        const match = summaries.find(row => row.value.request_id === probe.requestID)
        if (probe.errorType) {
          expect(events.some(event => event.event === 'tool' && event.tool.name === resultTool && event.tool.status === 'error')).toBe(true)
          expect(match).toBeDefined()
          const summary = match!.value
          const raw = await readFile(join(rawDirectory, match!.name.replace('.summary.private.json', '.raw.private.txt')))
          expect(raw.equals(Buffer.from(probe.raw, 'utf8'))).toBe(true)
          expect(summary).toMatchObject({ tool_call_id: 'call-ended-' + probe.name,
            request_id: probe.requestID, chars: probe.raw.length, parse: { valid: probe.valid } })
          expect(typeof summary.session_id).toBe('string')
          expect(summary.session_id.length).toBeGreaterThan(0)
          const trace = events.find(event => event.event === 'model_trace' && event.trace.request_id === probe.requestID)?.trace
          expect(summary.run_id).toBe(trace?.run_id)
          const rows = (await readFile(diagnosticPath, 'utf8')).trim().split('\n').map(line => JSON.parse(line))
          expect(rows.find(row => row.tool_call_id === summary.tool_call_id)).toMatchObject({
            request_id: summary.request_id, run_id: summary.run_id, session_id: summary.session_id,
            type: probe.errorType, executed: false,
          })
          expect(JSON.stringify(rows)).not.toMatch(/PRIVATE_RAW|PRIVATE_SCHEMA_VALUE/)
          observations.push({ scenario: probe.name, summary, exact_utf8_argument_bytes: true, sse_leaked_arguments: false })
        } else {
          expect(match).toBeUndefined()
          expect(summaries).toHaveLength(2)
          expect(files).toHaveLength(4)
          expect(events.some(event => event.event === 'tool' && event.tool.name === resultTool && event.tool.status === 'completed')).toBe(true)
          observations.push({ scenario: probe.name, successful_input_discarded: true })
        }
        await writeFile(join(directory, probe.name + '.sse.private.txt'), sse)
      }
    } finally {
      child.kill()
      model.stop(true)
      await Promise.race([child.exited, Bun.sleep(3_000)])
      await Promise.allSettled([output, errors])
      // Optional test-only artifacts contain synthetic provider inputs, never live credentials.
      if (Bun.env.DIAGNOSTIC_TEST_ARTIFACT_DIR) {
        await writeFile(join(directory, 'observations.private.json'), JSON.stringify({ observations, providerRequests }, null, 2))
        await cp(directory, Bun.env.DIAGNOSTIC_TEST_ARTIFACT_DIR, { recursive: true, errorOnExist: true, force: false })
      }
      await rm(directory, { recursive: true, force: true, maxRetries: 4 })
    }
  }, 60_000)

  for (const packaged of [false, true]) {
  test(`${packaged ? 'isolated release bundle' : 'source'} runs the authorized evidence tool and rejects unauthenticated calls`, async () => {
    const root = import.meta.dir.replace(/[\\/]src$/, "")
    const release = packaged ? await mkdtemp(join(tmpdir(), 'hbcn-runtime-release-')) : undefined
    if (release) {
      try {
        const build = await Bun.build({ entrypoints: [join(root, 'src/index.ts')], outdir: join(release, 'dist'), target: 'bun' })
        if (!build.success) throw new Error(build.logs.map(String).join('\n'))
        await cp(join(root, '.opencode'), join(release, '.opencode'), { recursive: true })
      } catch (error) {
        await rm(release, { recursive: true, force: true })
        throw error
      }
    }
    let modelRequests = 0
    let modelAuthorizationSeen = false
    let exposedTools: string[] = []
    const requestMetadata: Array<{ keys: string[]; roles: string[]; tools: string[] }> = []
    const receiptModels: string[] = []
    const releaseAcknowledgements: Array<() => void> = []
    let evidenceReachedModel = false
    let referenceReachedModel = false
    let businessRequests = 0
    let businessEvidenceText = ""
    let businessOffsets: number[] = []
    let businessPromptText = ""
    const businessPrompts: string[] = []
    let inlineRequests = 0
    let inlineContext = ""
    const ragQueries: unknown[] = []
    const retrievalCatalogs: string[][] = []
    const knowledgeCatalogs: string[][] = []
    const rag = Bun.serve({ hostname: "127.0.0.1", port: 0, async fetch(request) {
      expect(new URL(request.url).pathname).toBe("/api/v1/query")
      expect(request.headers.get("authorization")).toBe("Bearer rag-test-token")
      const body = await request.json() as { query: string; scope: string }
      ragQueries.push(body)
      if (body.query === 'KNOWLEDGE_ONLY_QUERY') return Response.json({ scope: body.scope,
        evidence: [{ document_id: 'local-policy', document_name: '本地制度', content: '仅凭本轮原文作答', page: 3,
          metadata: { scope: body.scope, chunk_id: 'local-chunk' } }], warnings: [] },
        { headers: { 'X-RAG-Contract-Version': '1.2.0' } })
      if (body.query.includes("failure")) return new Response(null, { status: 503 })
      return Response.json({ evidence: [{ document_id: "synthetic-policy", document_name: "隔离制度夹具", page: 7,
        content: "SYNTHETIC_POLICY_PASSAGE", metadata: { chunk_id: "policy-chunk" } }], warnings: [] })
    } })

    const model = Bun.serve({
      hostname: "127.0.0.1",
      port: 0,
      async fetch(request) {
        if (new URL(request.url).pathname !== "/v1/chat/completions") return new Response(null, { status: 404 })
        modelRequests += 1
        modelAuthorizationSeen ||= request.headers.get("authorization") === "Bearer test-hsbc-key"
        const body = await request.json() as {
          model?: string
          tools?: Array<{ function?: { name?: string } }>
          functions?: Array<{ name?: string }>
          messages?: Array<{ role?: string; content?: string }>
        }
        const toolNames = body.tools?.map((tool) => tool.function?.name || "") || body.functions?.map((tool) => tool.name || "") || []
        requestMetadata.push({ keys: Object.keys(body), roles: (body.messages || []).map((message) => message.role || ""), tools: toolNames })
        if (JSON.stringify(body.messages).includes('RESULT_RECEIPT_PROBE')) {
          receiptModels.push(body.model || '')
          expect(toolNames).toContain(resultTool)
          const text = JSON.stringify(body.messages)
          const latest = (body.messages || []).filter(message => message.role === 'tool').at(-1)
          if (text.includes('NO_SUBMISSION')) return new Response(chunks([
            responseChunk({ content: JSON.stringify(receipt) }, 'stop'),
          ]), { headers: { 'Content-Type': 'text/event-stream' } })
          if (latest) {
            if (text.includes('ACK_STALL')) await new Promise<void>(resolve => {
              releaseAcknowledgements.push(resolve)
              request.signal.addEventListener('abort', () => resolve(), { once: true })
            })
            if (text.includes('ACK_FAILURE')) return Response.json({ error: {
              type: 'invalid_request_error', message: 'Offline acknowledgement failure',
            } }, { status: 400 })
            // A broken final chat answer must neither corrupt nor replace the tool receipt.
            return new Response(chunks([responseChunk({ content: '{"items":[' }, 'stop')]),
              { headers: { 'Content-Type': 'text/event-stream' } })
          }
          return new Response(chunks([responseChunk({ tool_calls: [{ index: 0, id: 'call-receipt',
            type: 'function', function: { name: resultTool, arguments: text.includes('INVALID_ARGUMENTS')
              ? '{"items":[{"id":"receipt-rule","status":"invented","reason":"invalid"}]}'
              : JSON.stringify(receipt) } }] }, 'tool_calls')]),
            { headers: { 'Content-Type': 'text/event-stream' } })
        }
        if (JSON.stringify(body.messages).includes('KNOWLEDGE_ONLY_MARKER')) {
          knowledgeCatalogs.push(toolNames)
          expect(JSON.stringify(body.messages)).not.toContain('rag-test-token')
          const latest = (body.messages || []).filter(message => message.role === 'tool').at(-1)
          if (!latest) return new Response(chunks([responseChunk({ tool_calls: [{ index: 0, id: 'call-only-rag',
            type: 'function', function: { name: 'rag_search', arguments: JSON.stringify({ query: 'KNOWLEDGE_ONLY_QUERY', top_k: 2 }) } }] }, 'tool_calls')]),
            { headers: { 'Content-Type': 'text/event-stream' } })
          expect(latest.content).toContain('仅凭本轮原文作答')
          expect(latest.content).toContain('E1')
          return new Response(chunks([responseChunk({ content: '本轮原文支持此答复。[E1]' }, 'stop')]),
            { headers: { 'Content-Type': 'text/event-stream' } })
        }
        if (JSON.stringify(body.messages).includes("rule_review")) {
          retrievalCatalogs.push(toolNames)
          const failed = JSON.stringify(body.messages).includes("RETRIEVAL_FAILURE")
          const latest = (body.messages || []).filter(message => message.role === "tool").at(-1)
          if (latest?.content?.includes('business_result_accepted')) {
            return new Response(chunks([responseChunk({ content: '已提交。' }, 'stop')]),
              { headers: { 'Content-Type': 'text/event-stream' } })
          }
          if (!latest) return new Response(chunks([responseChunk({ tool_calls: [{ index: 0, id: "call-rag",
            type: "function", function: { name: "rag_search", arguments: JSON.stringify({ query: failed ? "policy failure" : "policy question", top_k: 2 }) } }] }, "tool_calls")]),
            { headers: { "Content-Type": "text/event-stream" } })
          if (failed) expect(latest.content).toContain("503")
          else {
            expect(latest.content).toContain("SYNTHETIC_POLICY_PASSAGE")
            expect(latest.content).toContain("synthetic-policy")
            expect(latest.content).toContain("policy-chunk")
          }
          return new Response(chunks([responseChunk({ tool_calls: [{ index: 0, id: 'call-business-result',
            type: 'function', function: { name: 'submit_business_review_result', arguments: JSON.stringify({ items: [
            { id: "policy-rule", status: "needs_review", reason: failed ? "知识库503，制度依据待核实" : "隔离制度夹具第7页：SYNTHETIC_POLICY_PASSAGE", reminder: [], evidence_refs: [] },
            { id: "independent-rule", status: "pass", reason: "独立原件条件已满足", reminder: [], evidence_refs: [] },
          ] }) } }] }, "tool_calls")]), { headers: { "Content-Type": "text/event-stream" } })
        }
        if (JSON.stringify(body.messages || []).includes("field_resolution")) {
          if (JSON.stringify(body.messages).includes("FAILED_BUSINESS_MARKER")) {
            return Response.json({ error: { message: "Maximum context length exceeded; synthetic-secret PRIVATE_DOCUMENT", type: "invalid_request_error" } }, { status: 400 })
          }
          if (JSON.stringify(body.messages).includes("QUERY_BUSINESS_MARKER")) {
            const latest = (body.messages || []).filter(message => message.role === "tool").at(-1)
            if (!latest) return new Response(chunks([responseChunk({ tool_calls: [{ index: 0, id: "call-page-evidence",
              type: "function", function: { name: toolName, arguments: JSON.stringify({ query: "Beneficiary", doc_code: "PAY", page: 2 }) } }] }, "tool_calls")]),
              { headers: { "Content-Type": "text/event-stream" } })
            let read = JSON.parse(latest.content || "{}")
            if (typeof read.content === "string") read = JSON.parse(read.content)
            expect(read.evidence).toHaveLength(1)
            expect(read.evidence[0]).toMatchObject({ doc_code: "PAY", page: 2,
              source: { text: "Beneficiary synthetic account 000123456" } })
            return new Response(chunks([responseChunk({ content: JSON.stringify({ items: [{ id: "PAY:account",
              value: "000123456", verification_status: "needs_review", reason: "合成读取夹具", reminder: "",
              evidence_refs: [{ doc_code: "PAY", page: 2, text: read.evidence[0].source.text }] }] }) }, "stop")]),
              { headers: { "Content-Type": "text/event-stream" } })
          }
          if (JSON.stringify(body.messages).includes("INLINE_CONTEXT_MARKER")) {
            inlineRequests += 1
            inlineContext = (body.messages || []).map(message => message.content || "").join("\n")
            return new Response(chunks([
              responseChunk({ content: JSON.stringify({ items: Array.from({ length: 15 }, (_, i) => ({ id: `inline:${i}`, value: `value:${i}`, verification_status: "needs_review", evidence_refs: [] })) }) }, "stop"),
            ]), { headers: { "Content-Type": "text/event-stream" } })
          }
          businessRequests += 1
          if (!businessPromptText) businessPromptText = (body.messages || []).filter(message => message.role === "user").map(message => message.content || "").join("\n")
          businessPrompts.push((body.messages || []).filter(message => message.role === "user").map(message => message.content || "").join("\n"))
          const reads = (body.messages || []).filter(message => message.role === "tool").map(message => {
            let result = JSON.parse(message.content || "{}")
            if (typeof result.content === "string") result = JSON.parse(result.content)
            return result
          })
          const latest = reads.at(-1)
          const delayedBusiness = JSON.stringify(body.messages).includes("DELAYED_BUSINESS_MARKER")
          if (delayedBusiness) await Bun.sleep(5_500)
          if (!latest?.complete && !(delayedBusiness && latest)) {
            return new Response(chunks([
              responseChunk({ tool_calls: [{ index: 0, id: `call-business-${businessRequests}`, type: "function", function: { name: toolName, arguments: JSON.stringify({ query: "legacy raw evidence", offset: latest?.next_offset ?? 0 }) } }] }, "tool_calls"),
            ]), { headers: { "Content-Type": "text/event-stream" } })
          }
          businessEvidenceText = reads.map(read => read.text || "").join("")
          businessOffsets = reads.map(read => read.offset)
          return new Response(chunks([
            responseChunk({ content: JSON.stringify({ items: ["amount", "buyer", "seller"].map(field => ({ id: `invoice-1:${field}`, value: field === "amount" ? "12000.00" : field, value_origin: "ai", verification_status: "needs_review", confidence: null, reason: "离线合成证据", reminder: "", evidence_refs: [] })) }) }, "stop"),
          ]), { headers: { "Content-Type": "text/event-stream" } })
        }
        if (modelRequests === 1) {
          exposedTools = toolNames
          return new Response(chunks([
            responseChunk({ content: 'TOOL_PREAMBLE_MUST_NOT_BE_AN_ANSWER' }),
            responseChunk({
              tool_calls: [{
                index: 0,
                id: "call-evidence",
                type: "function",
                function: { name: toolName, arguments: JSON.stringify({ query: "business evidence" }) },
              }],
            }, "tool_calls"),
          ]), { headers: { "Content-Type": "text/event-stream" } })
        }
        evidenceReachedModel ||= JSON.stringify(body.messages || []).includes(evidenceMarker)
        referenceReachedModel ||= (body.messages || []).some((message) =>
          typeof message.content === 'string' && message.content.includes('"reference_id":"E1"'),
        )
        return new Response(chunks([
          responseChunk({ content: "This is a safe mock answer." }, "stop"),
        ]), { headers: { "Content-Type": "text/event-stream" } })
      },
    })

    const child = Bun.spawn([process.execPath, "run", packaged ? "dist/index.js" : "src/index.ts"], {
      cwd: release || root,
      env: {
        ...Bun.env,
        AI_API_KEY: "test-hsbc-key",
        AI_BASE_URL: `http://127.0.0.1:${model.port}/v1`,
        // The runtime only serves approved models; the local fake provider ignores
        // the name, so the harness must use the real one to boot at all.
        AI_MODEL: "deepseek-v4.1-flash",
        ASSISTANT_RUNTIME_TOKEN: "runtime-test-token",
        PKULAW_MCP_TOKEN: "",
        RAG_BASE_URL: `http://127.0.0.1:${rag.port}`,
        RAG_SERVICE_TOKEN: "rag-test-token",
        ASSISTANT_RUNTIME_PORT: "0",
        AI_REQUEST_TIMEOUT_MS: "10000",
        ASSISTANT_RUNTIME_MAX_CONCURRENT_RUNS: "1",
        NODE_PATH: "",
      },
      stdout: "pipe",
      stderr: "pipe",
    })

    let stdout = ""
    let stderr = ""
    const runtimeOutput = (async () => {
      const decoder = new TextDecoder()
      const reader = child.stdout.getReader()
      try {
        while (true) {
          const { value, done } = await reader.read()
          if (done) break
          stdout += decoder.decode(value, { stream: true })
        }
      } finally {
        reader.releaseLock()
      }
    })()
    const runtimeErrors = (async () => {
      const decoder = new TextDecoder()
      const reader = child.stderr.getReader()
      try {
        while (true) {
          const { value, done } = await reader.read()
          if (done) break
          stderr += decoder.decode(value, { stream: true })
        }
      } finally {
        reader.releaseLock()
      }
    })()

    try {
      const started = Date.now()
      let runtimePort: number | undefined
      while (Date.now() - started < 20_000 && runtimePort === undefined) {
        runtimePort = Number(stdout.match(/listening on [^:]+:(\d+)/)?.[1]) || undefined
        if (!runtimePort) await Bun.sleep(100)
      }
      expect(runtimePort, `runtime did not start: ${stdout}\n${stderr}`).toBeDefined()

      const baseURL = `http://127.0.0.1:${runtimePort}`
      const health = await fetch(`${baseURL}/healthz`)
      expect(await health.json()).toMatchObject({ status: "ok", configured: true })
      expect((await fetch(`${baseURL}/readyz`)).status).toBe(401)
      expect((await fetch(`${baseURL}/readyz`, { headers: { Authorization: 'Bearer wrong-token' } })).status).toBe(401)
      const ready = await fetch(`${baseURL}/readyz`, { headers: { Authorization: 'Bearer runtime-test-token' } })
      expect(ready.status).toBe(200)
      expect(await ready.json()).toMatchObject({ status: 'ready', configured: true, assistant_protocol: 2 })
      expect((await fetch(`${baseURL}/mcp/status`)).status).toBe(401)
      const mcp = await fetch(`${baseURL}/mcp/status`, { headers: { Authorization: 'Bearer runtime-test-token' } })
      expect(mcp.status).toBe(200)
      expect(await mcp.json()).toEqual({ servers: [{ name: 'pkulaw-law-search', status: { status: 'disabled' } }] })
      expect(modelRequests).toBe(0)

      const unauthorized = await fetch(`${baseURL}/runs`, { method: "POST", body: "{}" })
      expect(unauthorized.status).toBe(401)

      for (const protocol of [undefined, 1, 3]) {
        const stale = await fetch(`${baseURL}/runs`, {
          method: "POST",
          headers: { Authorization: "Bearer runtime-test-token", "Content-Type": "application/json" },
          body: JSON.stringify({ assistant_protocol: protocol, message: 'old client', instructions: '', conversation: [], evidence: [] }),
        })
        expect(stale.status).toBe(422)
      }
      expect(modelRequests).toBe(0)

      const response = await fetch(`${baseURL}/runs`, {
        method: "POST",
        headers: { Authorization: "Bearer runtime-test-token", "Content-Type": "application/json" },
        body: JSON.stringify({
          assistant_protocol: 2,
          message: "Summarize the reviewed evidence",
          instructions: "Return a concise evidence-based answer.",
          conversation: [],
          evidence: [{ type: "rule", id: "rule-1", reference_id: 'E1', text: evidenceMarker, source: "approved rule" }],
        }),
      })
      expect(response.status).toBe(200)
      const stream = await response.text()

      expect(modelRequests, JSON.stringify({ stream, stdout, stderr, requestMetadata })).toBe(2)
      expect(modelAuthorizationSeen).toBe(true)
      expect([...exposedTools].sort(), JSON.stringify(requestMetadata)).toEqual(["rag_search", toolName].sort())
      expect(evidenceReachedModel).toBe(true)
      expect(referenceReachedModel).toBe(true)
      expect(stream).toContain('"status":"running"')
      expect(stream).toContain('"status":"completed"')
      expect(stream, JSON.stringify({ stdout, stderr })).toContain("This is a safe mock answer.")
      expect(stream).not.toContain(evidenceMarker)
      expect(stream).not.toContain('TOOL_PREAMBLE_MUST_NOT_BE_AN_ANSWER')
      expect(stream).not.toContain("reasoning")

      const onlyKnowledge = await fetch(`${baseURL}/runs`, { method: 'POST',
        headers: { Authorization: 'Bearer runtime-test-token', 'Content-Type': 'application/json' },
        body: JSON.stringify({ assistant_protocol: 2, message: 'KNOWLEDGE_ONLY_MARKER', instructions: '只查本地知识库',
          conversation: [{ role: 'assistant', content: '历史联网结论仅作上下文' }], evidence: [], source_policy: 'knowledge_only',
          knowledge: { base_url: `http://127.0.0.1:${rag.port}`, headers: { Authorization: 'Bearer rag-test-token' }, library: 'shared', scope: 'law' } }),
      })
      expect(onlyKnowledge.status).toBe(200)
      const knowledgeStream = await onlyKnowledge.text()
      expect(knowledgeStream, JSON.stringify({stderr})).toContain('本轮原文支持此答复。[E1]')
      expect(knowledgeStream).toContain('"knowledge_evidence"')
      expect(knowledgeStream).not.toContain('rag-test-token')
      expect(knowledgeCatalogs.length).toBe(2)
      for (const catalog of knowledgeCatalogs) expect(catalog).toEqual(['rag_search'])
      expect(ragQueries.at(-1)).toEqual({ query: 'KNOWLEDGE_ONLY_QUERY', scope: 'law', top_k: 2 })
      ragQueries.length = 0

      // A following auto run regains the original tools; no host permission mutation.
      const afterKnowledge = await fetch(`${baseURL}/runs`, { method: 'POST',
        headers: { Authorization: 'Bearer runtime-test-token', 'Content-Type': 'application/json' },
        body: JSON.stringify({ assistant_protocol: 2, message: 'Summarize the reviewed evidence', instructions: '',
          conversation: [], evidence: [{ type: 'rule', reference_id: 'E1', text: evidenceMarker, source: 'approved rule' }] }),
      })
      expect(await afterKnowledge.text()).toContain('This is a safe mock answer.')
      expect([...exposedTools].sort()).toEqual(['rag_search', toolName].sort())

      const businessPayload = {
        parse_run_id: "parse-test",
        documents: [{ source_scope: "invoice-1", text: "金额 12000.00" + "x".repeat(140_000) }],
        items: ["amount", "buyer", "seller"].map(field => ({ id: `invoice-1:${field}` })),
      }
      const businessResponse = await fetch(`${baseURL}/runs`, {
        method: "POST",
        headers: { Authorization: "Bearer runtime-test-token", "Content-Type": "application/json" },
        body: JSON.stringify({
          assistant_protocol: 2,
          mode: "business",
          operation: "field_resolution",
          message: "Execute authorized business analysis",
          instructions: "Preserve every id and return structured JSON.",
          conversation: [],
          evidence: businessPayload.documents,
          business_payload: businessPayload,
        }),
      })
      expect(businessResponse.status).toBe(200)
      const businessStream = await businessResponse.text()
      expect(businessStream).toContain('"event":"model_trace"')
      expect(businessStream).toContain('"structured":{"items"')
      expect(businessStream).toContain('"id":"invoice-1:amount"')
      expect(businessStream).toContain('"value":"12000.00"')
      expect(businessStream).toContain('"id":"invoice-1:buyer"')
      expect(businessStream).toContain('"id":"invoice-1:seller"')
      expect(businessEvidenceText).toBe(JSON.stringify(businessPayload))
      expect(businessOffsets).toEqual(Array.from({ length: 9 }, (_, i) => i * 16_000))
      expect(businessRequests).toBe(10)
      const toolEvents = businessStream.split(/\r?\n/).filter(line => line.startsWith("data:")).map(line => JSON.parse(line.slice(5))).filter(event => event.event === "tool" && event.tool.status === "completed")
      expect(toolEvents).toHaveLength(9)
      expect(toolEvents[0].tool.evidence_read).toMatchObject({ offset: 0, end: 16_000, complete: false, returned_chars: 16_000, remaining_offsets: 8 })
      expect(toolEvents.at(-1).tool.evidence_read).toMatchObject({ offset: 128_000, complete: true, remaining_offsets: 0 })
      expect(toolEvents[0].tool.evidence_read).not.toHaveProperty("text")

      const executeBusiness = (payload: Record<string, unknown>, note = "") => fetch(`${baseURL}/runs`, {
        method: "POST", headers: { Authorization: "Bearer runtime-test-token", "Content-Type": "application/json" },
        // Notes travel through instructions: a sliced payload is deliberately absent from the
        // prompt, so a marker inside the payload body would never reach the model.
        body: JSON.stringify({ assistant_protocol: 2, mode: "business", operation: "field_resolution", message: "Execute authorized business analysis", instructions: "Return every item" + note, conversation: [], evidence: [], business_payload: payload }),
      })
      const queryStream = await (await executeBusiness({ items: [{ id: "PAY:account" }], documents: [
        { doc_code: "PAY", sources: [{ page: 1, text: "Unrelated synthetic page" }, { page: 2, text: "Beneficiary synthetic account 000123456" }] },
        { doc_code: "OTHER", sources: [{ page: 2, text: "Beneficiary another document" }] },
      ] }, " QUERY_BUSINESS_MARKER")).text()
      expect(queryStream).toContain('"value":"000123456"')
      expect(queryStream).toContain('"delivery":"query"')
      expect(queryStream).toContain('"result_count":1')
      // Inline delivery: the payload fits the 128000 budget, so it is handed over whole and the
      // model can finish without unnecessary reads, while retrieval tools remain available.
      const inlinePayload = { source_scope: { doc_code: "inline-doc", source_sha256: "synthetic" }, task_version: "synthetic-version", items: Array.from({ length: 15 }, (_, i) => ({ id: `inline:${i}` })), documents: [{ text: "INLINE_CONTEXT_MARKER" + "END_CONTEXT_MARKER" }] }
      inlinePayload.documents[0].text += "x".repeat(90_000 - JSON.stringify(inlinePayload).length)
      expect(JSON.stringify(inlinePayload).length).toBe(90_000)
      const inlineStream = await (await executeBusiness(inlinePayload)).text()
      expect(inlineContext).toContain(JSON.stringify(inlinePayload))
      expect(inlineContext).toContain("无需重复读取本轮证据")
      expect(inlineRequests).toBe(1)
      expect(inlineStream).not.toContain('"event":"tool"')
      expect(inlineStream).toContain('"id":"inline:14"')
      expect(inlineStream).toContain('"structured":{"items"')
      expect(inlineStream).toContain('"evidence_reads":[]')
      expect(inlineStream).toContain('"input_delivery":"inline"')
      expect(inlineStream).toContain('"required_slices":0')

      // Both success and failure must reach the model through the SDK tool loop in business mode.
      for (const failure of [false, true]) {
        const response = await fetch(`${baseURL}/runs`, {
          method: "POST", headers: { Authorization: "Bearer runtime-test-token", "Content-Type": "application/json" },
          body: JSON.stringify({ assistant_protocol: 2, mode: "business", operation: "rule_review",
            message: "Review rules", instructions: failure ? "RETRIEVAL_FAILURE" : "Review policy",
            conversation: [], evidence: [], business_payload: { items: [{ id: "policy-rule" }, { id: "independent-rule" }] } }),
        })
        const events = (await response.text()).split(/\r?\n/).filter(line => line.startsWith("data:")).map(line => JSON.parse(line.slice(5)))
        expect(events.some(event => event.event === "tool" && event.tool.name === "rag_search"
          && event.tool.status === (failure ? "error" : "completed"))).toBe(true)
        expect(events.some(event => event.event === "model_trace" && event.trace.runtime_event === "tool"
          && event.trace.name === "rag_search" && event.trace.status === (failure ? "error" : "completed"))).toBe(true)
        const result = events.find(event => event.event === "assistant_result")
        expect(result.structured.items).toHaveLength(2)
        expect(result.structured.items[1]).toMatchObject({ id: "independent-rule", status: "pass" })
        expect(result.structured.items[0].reason).toContain(failure ? "503" : "第7页")
      }
      expect(ragQueries).toEqual([
        { query: "policy question", scope: "business_rules", top_k: 2 },
        { query: "policy failure", scope: "business_rules", top_k: 2 },
      ])
      for (const catalog of retrievalCatalogs) expect(catalog.sort()).toEqual([...exposedTools, PUBLIC_FX_TOOL, resultTool].sort())

      for (const scenario of ['VALID', 'GLM', 'NO_SUBMISSION', 'INVALID_ARGUMENTS', 'ACK_FAILURE', 'ACK_STALL']) {
        const start = receiptModels.length
        const selectedModel = scenario === 'GLM' ? 'glm-5.3' : 'deepseek-v4.1-flash'
        const controller = new AbortController()
        const guard = scenario === 'ACK_STALL' ? setTimeout(() => controller.abort(), 3_000) : undefined
        let text: string
        try {
        const response = await fetch(`${baseURL}/runs`, {
          method: 'POST', headers: { Authorization: 'Bearer runtime-test-token', 'Content-Type': 'application/json' },
          signal: controller.signal,
          body: JSON.stringify({ assistant_protocol: 2, mode: 'business', operation: 'rule_review',
            model: selectedModel,
            message: 'Offline receipt probe', instructions: `RESULT_RECEIPT_PROBE ${scenario}`,
            conversation: [], evidence: [], business_payload: { items: [{ id: 'receipt-rule' }] } }),
        })
        text = await response.text()
        } finally {
          if (guard) clearTimeout(guard)
          for (const release of releaseAcknowledgements.splice(0)) release()
        }
        const events = text.split(/\r?\n/).filter(line => line.startsWith('data:'))
          .map(line => JSON.parse(line.slice(5)))
        const result = events.find(event => event.event === 'assistant_result')
        expect(result?.answer).toBeNull()
        expect(result?.structured, scenario).toEqual(['VALID', 'GLM', 'ACK_FAILURE', 'ACK_STALL'].includes(scenario) ? receipt : null)
        expect(receiptModels.length).toBeGreaterThan(start)
        expect(receiptModels.slice(start).every(model => model === selectedModel)).toBe(true)
        if (scenario === 'VALID') expect(events.some(event => event.event === 'tool'
          && event.tool.name === resultTool && event.tool.status === 'completed')).toBe(true)
        if (scenario === 'INVALID_ARGUMENTS') expect(events.some(event => event.event === 'tool'
          && event.tool.name === resultTool && event.tool.status === 'error')).toBe(true)
        // A valid receipt completes before a failing or stalled acknowledgement;
        // the next scenario also verifies that the concurrency slot is released.
      }

      // Over the budget the payload is NOT inlined: the prompt carries only the manifest and every
      // slice still has to arrive through the tool, so no evidence is dropped.
      const oversizePayload = { source_scope: { doc_code: "oversize-doc", source_sha256: "synthetic" }, task_version: "synthetic-version", items: Array.from({ length: 15 }, (_, i) => ({ id: `oversize:${i}` })), documents: [{ text: "OVERSIZE_CONTEXT_MARKER" + "x".repeat(140_000) }] }
      const oversizeLength = JSON.stringify(oversizePayload).length
      const oversizeSlices = Math.ceil(oversizeLength / 16_000)
      expect(oversizeLength).toBeGreaterThan(128_000)
      const oversizeStream = await (await executeBusiness(oversizePayload)).text()
      const oversizeEvents = oversizeStream.split(/\r?\n/).filter(line => line.startsWith("data:")).map(line => JSON.parse(line.slice(5)))
      const oversizeTrace = oversizeEvents.find(event => Array.isArray(event.trace?.evidence_reads))?.trace
      // The prompt is located by the input hash: a sliced run never contains payload ids.
      const oversizePrompt = businessPrompts.find(text => text.includes(oversizeTrace.input_sha256))
      expect(oversizePrompt).toBeDefined()
      expect(oversizePrompt).not.toContain("x".repeat(1_000))
      expect(oversizePrompt).toContain("sha256=")
      expect(oversizePrompt).toContain("按业务需要自主查阅")
      expect(oversizePrompt).not.toContain("必须先用证据读取工具")
      expect(oversizeTrace.input_chars).toBe(oversizeLength)
      expect(oversizeTrace.input_delivery).toBe("sliced")
      expect(oversizeTrace.required_slices).toBe(oversizeSlices)
      expect(oversizeTrace.evidence_reads).toHaveLength(oversizeSlices)
      expect(oversizeTrace.evidence_reads.every((read: { returned_chars: number }) => read.returned_chars > 0)).toBe(true)
      expect(oversizeStream).toContain('"structured":{"items"')

      const delayedPayload = { test_marker: "DELAYED_BUSINESS_MARKER", ...businessPayload }
      const delayedStarted = Date.now()
      const delayedResponse = await executeBusiness(delayedPayload, " DELAYED_BUSINESS_MARKER")
      const delayedText = delayedResponse.text()
      // Capacity is one in this isolated runtime. A second business task waits
      // before session creation, then resumes automatically after the first.
      const queuedResponse = executeBusiness({ ...businessPayload, parse_run_id: 'queued-other-task' })
      let waiting = 0
      for (let i = 0; i < 50 && waiting === 0; i++) {
        const ready = await (await fetch(`${baseURL}/readyz`, {
          headers: { Authorization: 'Bearer runtime-test-token' },
        })).json() as { execution_pool: { capacity: number; active: number; waiting: number } }
        expect(ready.execution_pool.capacity).toBe(1)
        expect(ready.execution_pool.active).toBe(1)
        waiting = ready.execution_pool.waiting
        if (!waiting) await Bun.sleep(20)
      }
      expect(waiting).toBe(1)
      const delayedStream = await delayedText
      expect(Date.now() - delayedStarted).toBeGreaterThan(10_000)
      expect(delayedStream).not.toContain("OpenCode agent run timed out")
      expect(delayedStream).toContain('"structured":{"items"')
      const delayedEvents = delayedStream.split(/\r?\n/).filter(line => line.startsWith("data:")).map(line => JSON.parse(line.slice(5)))
      const delayedTrace = delayedEvents.find(event => Array.isArray(event.trace?.evidence_reads))?.trace
      expect(delayedTrace.input_chars).toBe(JSON.stringify(delayedPayload).length)
      expect(delayedTrace.input_delivery).toBe("sliced")
      expect(delayedTrace.required_slices).toBe(9)
      expect(delayedTrace.evidence_reads).toHaveLength(1)
      expect(delayedTrace.evidence_reads[0]).toMatchObject({ offset: 0, end: 16_000, complete: false, returned_chars: 16_000, remaining_offsets: 8 })
      expect(delayedTrace.evidence_reads[0]).not.toHaveProperty("text")
      const queued = await queuedResponse
      expect(queued.status).toBe(200)
      const queuedStream = await queued.text()
      expect(queuedStream).toContain('"structured":{"items"')
      expect(queuedStream).toContain('"runtime_event":"admission"')

      const failedStream = await (await executeBusiness({ test_marker: "FAILED_BUSINESS_MARKER", items: [{ id: "synthetic:failed" }] })).text()
      const failedEvents = failedStream.split(/\r?\n/).filter(line => line.startsWith("data:")).map(line => JSON.parse(line.slice(5)))
      expect(failedEvents.find(event => event.event === "warning")).toMatchObject({
        message: "OpenCode agent run did not complete",
        error: { event: "session.execution.failed", type: "provider.invalid-request", status: 400, reason: "context_limit" },
      })
      expect(failedEvents.find(event => event.event === "assistant_result")).toMatchObject({ answer: null, structured: null })
      expect(failedStream).not.toMatch(/synthetic-secret|PRIVATE_DOCUMENT/)
    } finally {
      for (const release of releaseAcknowledgements.splice(0)) release()
      child.kill()
      model.stop(true)
      rag.stop(true)
      await Promise.race([child.exited, Bun.sleep(3_000)])
      await Promise.allSettled([runtimeOutput, runtimeErrors])
      if (release) await rm(release, { recursive: true, force: true, maxRetries: 4 })
    }
  }, 120_000)
  }

  test("refuses to serve a model outside the approved release list", async () => {
    const child = Bun.spawn([process.execPath, "run", "src/index.ts"], {
      cwd: import.meta.dir.replace(/[\\/]src$/, ""),
      env: {
        ...Bun.env,
        AI_API_KEY: "test-hsbc-key",
        AI_BASE_URL: "http://127.0.0.1:1/v1",
        AI_MODEL: "qwen3.8-max",
        ASSISTANT_RUNTIME_TOKEN: "runtime-test-token",
        ASSISTANT_RUNTIME_PORT: "0",
      },
      stdout: "pipe",
      stderr: "pipe",
    })
    const errors = await new Response(child.stderr).text()
    expect(await child.exited).toBe(1)
    expect(errors).toContain("not an approved model")
    expect(errors).toContain("deepseek-v4.1-flash")
  }, 60_000)
})
