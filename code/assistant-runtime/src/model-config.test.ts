import { expect, test } from "bun:test"
import { readFileSync } from "node:fs"
import { runInNewContext } from "node:vm"
import { APPROVED_MODELS, providerModels } from "./model-config"

test("approved models use their SDK catalog capabilities without the project output cap", () => {
  expect(APPROVED_MODELS).toEqual(["deepseek-v4.1-flash", "glm-5.3", "qwen3.8-flash"])
  expect(providerModels("deepseek-v4.1-flash")).toEqual({
    "deepseek-v4.1-flash": { name: "deepseek-v4.1-flash", limit: { context: 1_000_000, input: undefined, output: 384_000 } },
    "glm-5.3": { name: "glm-5.3", limit: { context: 1_000_000, input: undefined, output: 131_072 } },
    "qwen3.8-flash": { name: "qwen3.8-flash", limit: { context: 1_000_000, input: undefined, output: 131_072 } },
  })
  for (const id of ["", "qwen3.8-max", "deepseek-v4-flash", "deepseek-v4.1-flash-typo"]) {
    expect(() => providerModels(id)).toThrow("Unapproved runtime model")
  }
})

test("actual getHost passes model limits to SDK creation and caches the host", async () => {
  // Execute the actual function without index.ts's workspace/server bootstrap.
  // The SDK factory is an in-memory capture; no SDK host, sockets or model calls exist.
  const source = readFileSync(new URL("./index.ts", import.meta.url), "utf8")
  const getHostTs = source.slice(source.indexOf("function getHost() {"), source.indexOf("function sendSse("))
  const getHost = new Bun.Transpiler({ loader: "ts" }).transformSync(getHostTs)
  expect(getHost.startsWith("function getHost() {")).toBe(true)
  const calls: Array<{ config: { content: string } }> = []
  const registrations: Array<Record<string, any>> = []
  const host = Promise.resolve({ marker: "offline-host", mcp: { add: async (input: Record<string, any>) => { registrations.push(input) } } })
  const context = { configured: () => true, hostPromise: undefined, providerID: "hsbc-bailian",
    modelID: "deepseek-v4.1-flash", baseURL: "offline-placeholder", providerModels,
    permissions: [], businessPermissions: [], BUSINESS_RESULT_TOOL: 'submit_business_review_result',
    EVIDENCE_TOOL: "read_authorized_evidence", RAG_TOOL: "rag_search", runtimePlugin: () => ({}), workspace: "offline-workspace",
    PKULAW_SERVER: "pkulaw-law-search", PKULAW_URL: "https://example.invalid/mcp-law-search-service",
    waitForMcpCatalog: async () => ({ ready: true }),
    pkulawToken: "offline-placeholder", ragBaseURL: "http://127.0.0.1:8011", ragServiceToken: "offline-placeholder",
    OpenCode: { create: (options: { config: { content: string } }) => { calls.push(options); return host } } }
  const first = runInNewContext(getHost + "\ngetHost()", context)
  const second = runInNewContext(getHost + "\ngetHost()", context)
  expect(second).toBe(first)
  expect(await first).toBe(await host)
  expect(calls).toHaveLength(1)
  const config = JSON.parse(calls[0]!.config.content)
  expect(config.providers["hsbc-bailian"].models).toEqual(providerModels("deepseek-v4.1-flash"))
  expect(registrations).toHaveLength(1)
  expect(registrations[0]).toMatchObject({
    server: "pkulaw-law-search", location: { directory: "offline-workspace" },
    config: { type: "remote", disabled: false, oauth: false, codemode: false, protocol: "legacy",
      timeout: { startup: 30_000, catalog: 30_000, execution: 120_000 },
      headers: { Authorization: "Bearer offline-placeholder" } },
  })
  expect(config).not.toHaveProperty("mcp")
  expect(config.agents["loan-business-analysis"].model).toBe("hsbc-bailian/deepseek-v4.1-flash")
  const system = config.agents["loan-business-analysis"].system
  expect(system).toContain("质量/冲突/关联标签是核查线索")
  expect(system).toContain("语言或详略差异不等于矛盾")
  expect(system).toContain("源规则要求全部必做条件满足时，已证实违反适用必做条件则整项fail")
  expect(system).toContain("尚未证实违反且确因缺证据或待必需外部核验无法结论时保留needs_review")
  expect(system).toContain("旧skip不是依据")
  expect(system).toContain("不编造原件、页码、BBox或外部核验")
  expect(config).not.toHaveProperty("compaction")
  expect(config.providers["hsbc-bailian"].models["deepseek-v4.1-flash"]).not.toHaveProperty("body")
  context.pkulawToken = ""
  context.hostPromise = undefined
  await runInNewContext(getHost + "\ngetHost()", context)
  expect(registrations.at(-1)?.config.disabled).toBe(true)
  expect(registrations.at(-1)?.config.headers).toBeUndefined()
  context.configured = () => false
  expect(() => runInNewContext(getHost + "\ngetHost()", context)).toThrow("Runtime model configuration is incomplete")
})
