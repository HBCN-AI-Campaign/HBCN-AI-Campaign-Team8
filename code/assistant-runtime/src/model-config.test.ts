import { expect, test } from "bun:test"
import { readFileSync } from "node:fs"
import { runInNewContext } from "node:vm"
import { APPROVED_MODELS, providerModels } from "./model-config"

test("approved model uses catalog context and keeps the project's output cap", () => {
  expect(APPROVED_MODELS).toEqual(["deepseek-v4.1-flash"])
  expect(providerModels("deepseek-v4.1-flash")).toEqual({
    "deepseek-v4.1-flash": { name: "deepseek-v4.1-flash", limit: { context: 1_000_000, output: 32_000 } },
  })
  for (const id of ["", "qwen3.8-flash", "deepseek-v4-flash", "deepseek-v4.1-flash-typo"]) {
    expect(() => providerModels(id)).toThrow("Unapproved runtime model")
  }
})

test("actual getHost passes model limits to SDK creation and caches the host", async () => {
  // Execute the actual function without index.ts's workspace/server bootstrap.
  // The SDK factory is an in-memory capture; no SDK host, sockets or model calls exist.
  const source = readFileSync(new URL("./index.ts", import.meta.url), "utf8")
  const getHost = source.slice(source.indexOf("function getHost() {"), source.indexOf("function sendSse("))
  expect(getHost.startsWith("function getHost() {")).toBe(true)
  const calls: Array<{ config: { content: string } }> = []
  const host = Promise.resolve({ marker: "offline-host" })
  const context = { configured: () => true, hostPromise: undefined, providerID: "hsbc-bailian",
    modelID: "deepseek-v4.1-flash", baseURL: "offline-placeholder", providerModels,
    permissions: [], EVIDENCE_TOOL: "read_authorized_evidence", runtimePlugin: () => ({}),
    OpenCode: { create: (options: { config: { content: string } }) => { calls.push(options); return host } } }
  const first = runInNewContext(getHost + "\ngetHost()", context)
  const second = runInNewContext(getHost + "\ngetHost()", context)
  expect(first).toBe(host)
  expect(second).toBe(host)
  expect(calls).toHaveLength(1)
  const config = JSON.parse(calls[0]!.config.content)
  expect(config.providers["hsbc-bailian"].models).toEqual(providerModels("deepseek-v4.1-flash"))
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
  context.configured = () => false
  expect(() => runInNewContext(getHost + "\ngetHost()", context)).toThrow("Runtime model configuration is incomplete")
})
