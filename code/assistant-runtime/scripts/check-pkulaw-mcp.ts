// Run from code/assistant-runtime. Credentials are read from its ignored .env.
// Default: initialize/list only. --catalog inspects tools without a model call.
// --query makes one public-law chat smoke run; --invalid-token checks failure isolation.
// --business checks structured review; --rag selects internal knowledge instead of law.
import { join } from "node:path"

const query = Bun.argv.includes("--query")
const catalog = Bun.argv.includes("--catalog")
const invalidToken = Bun.argv.includes("--invalid-token")
const business = Bun.argv.includes("--business")
const rag = Bun.argv.includes("--rag")
let exposedTools: string[] = []
const model = catalog ? Bun.serve({ hostname: "127.0.0.1", port: 0, async fetch(request) {
  const body = await request.json() as any
  exposedTools = (body.tools ?? []).map((tool: any) => tool.function?.name ?? tool.name)
  return new Response(`data: ${JSON.stringify({ id: "catalog-check", object: "chat.completion.chunk", created: 1,
    model: "deepseek-v4.1-flash", choices: [{ index: 0, delta: { role: "assistant", content: business ? '{"items":[]}' : "Catalog inspected." }, finish_reason: "stop" }] })}\n\ndata: [DONE]\n\n`,
    { headers: { "Content-Type": "text/event-stream" } })
} }) : undefined
const child = Bun.spawn([process.execPath, "run", "src/index.ts"], {
  cwd: join(import.meta.dir, ".."),
  env: { ...Bun.env, ASSISTANT_RUNTIME_PORT: "0", AI_REQUEST_TIMEOUT_MS: "180000",
    ...(invalidToken ? { PKULAW_MCP_TOKEN: "invalid-smoke-token" } : {}),
    ...(model ? { AI_BASE_URL: `http://127.0.0.1:${model.port}/v1`, AI_API_KEY: "catalog-check-no-model-call" } : {}),
  },
  stdout: "pipe", stderr: "pipe",
})
let output = ""
const drain = (async () => {
  for await (const chunk of child.stdout) output += new TextDecoder().decode(chunk)
})()
// Do not forward SDK/provider logs, which can include request details.
const errors = new Response(child.stderr).text()
const started = Date.now()
try {
  let port: string | undefined
  while (!port && Date.now() - started < 60_000) {
    port = output.match(/listening on [^:]+:(\d+)/)?.[1]
    if (!port) await Bun.sleep(100)
  }
  if (!port) throw new Error("Isolated runtime did not start")
  const base = `http://127.0.0.1:${port}`
  const headers = { Authorization: `Bearer ${Bun.env.ASSISTANT_RUNTIME_TOKEN}` }
  let state: any
  do {
    const response = await fetch(`${base}/mcp/status`, { headers, signal: AbortSignal.timeout(60_000) })
    if (!response.ok) throw new Error(`MCP status HTTP ${response.status}`)
    state = await response.json()
    if (!state.servers.some((server: any) => server.status.status === "pending")) break
    await Bun.sleep(200)
  } while (Date.now() - started < 65_000)
  console.log(JSON.stringify({ phase: "mcp_status", elapsed_ms: Date.now() - started, ...state }))
  if (invalidToken) {
    if (!state.servers.some((server: any) => ["failed", "needs_auth"].includes(server.status.status))) {
      throw new Error("Invalid token did not produce a failed MCP status")
    }
    const ready = await fetch(`${base}/readyz`, { headers })
    if (!ready.ok) throw new Error("MCP failure prevented runtime readiness")
    console.log(JSON.stringify({ phase: "failure_isolation", ready_status: ready.status }))
    process.exitCode = 0
  } else {
    if (!state.servers.some((server: any) => server.name === "pkulaw-law-search" && server.status.status === "connected")) {
      throw new Error("PKULaw MCP is not connected")
    }
    if (query || catalog || business) {
      const businessPayload = { items: [{ id: "public-policy-check", definition: rag
        ? "内部业务制度对境外贷款用途与真实性材料有什么核查口径？目前没有提供制度原文，请核对知识库中的实际依据后给出初判与缺口。"
        : "商业银行办理境外贷款应遵守哪些审慎经营及风险管理要求？目前缺少法规原文，请核对公开法规依据，并说明返回的是片段还是全文及其现行效力限制。" }] }
      const response = await fetch(`${base}/runs`, {
        method: "POST", headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ assistant_protocol: 2, mode: business ? "business" : "chat", conversation: [], evidence: [],
          ...(business ? { operation: "rule_review", business_payload: businessPayload } : {}),
          message: "请调用北大法宝 pkulaw-law-search_search_law_articles 一次，query_text填写商业银行办理境外贷款的审慎经营和风险管理要求，size=5。只作一次法条检索，不调用其他工具，不作补查；依据实际返回给出最多两条法规名称、文号及原始链接；未取得正文须明确说明。法条片段不是整部全文。请简短回答，不作贷款审批。",
          instructions: business
            ? "这是公开业务问题的结构化初判验收，不含客户材料。按items.definition自主核对依据，最多检索一次，不补查。不得凭记忆编造来源。只输出JSON {items:[{id,status,confidence:null,reason,reminder:[],evidence_refs:[]}]}，status使用pass/fail/needs_review/not_applicable；未有真实业务材料不能宣称已完成客户合规审核。reason保留实际来源名称、文号、链接或页码及缺口。"
            : "这是获准的公开法规连接验收。必须真实调用法宝；工具失败则据实说明，不可凭记忆补法规。",
        }), signal: AbortSignal.timeout(200_000),
      })
      if (!response.ok) throw new Error(`Chat HTTP ${response.status}`)
      const events = (await response.text()).split(/\r?\n/).filter(line => line.startsWith("data: ")).map(line => JSON.parse(line.slice(6)))
      const tools = events.filter(event => event.event === "tool").map(event => event.tool)
      const result = events.find(event => event.event === "assistant_result")
      const traces = events.filter(event => event.event === "model_trace").map(event => event.trace)
      console.log(JSON.stringify({ phase: business ? "business" : "chat", elapsed_ms: Date.now() - started, tools, traces, answer: result?.answer ?? null, structured: result?.structured ?? null }))
      if (catalog) {
        console.log(JSON.stringify({ phase: "catalog", exposed_tools: exposedTools }))
        if (!exposedTools.includes("pkulaw-law-search_search_laws") || !exposedTools.includes("pkulaw-law-search_search_law_articles")) {
          throw new Error("PKULaw tools are missing from the model catalog")
        }
      }
      if (query && (!tools.some(tool => tool.name === "pkulaw-law-search_search_law_articles" && tool.status === "completed") || !result?.answer)) {
        throw new Error("No completed PKULaw tool call and final answer")
      }
      if (business && !catalog && (!tools.some(tool => tool.name === (rag ? "rag_search" : "pkulaw-law-search_search_law_articles") && tool.status === "completed")
        || result?.structured?.items?.[0]?.id !== "public-policy-check")) {
        throw new Error("No completed review retrieval and structured result")
      }
    }
  }
} finally {
  child.kill("SIGTERM")
  await Promise.race([child.exited, Bun.sleep(3_000)])
  if (child.exitCode === null) child.kill("SIGKILL")
  await child.exited
  await Promise.allSettled([drain, errors])
  model?.stop(true)
}
