import { expect, test } from "bun:test"
import { cp, mkdtemp, readFile, rm } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"

test("SDK 2.0.32 prompt format and agent request.body do not reach the compatible provider", async () => {
  // An isolated capability probe, NOT a production workaround. It deliberately
  // submits the old V1 format option and the typed agent body configuration so
  // that a local fake provider can establish whether either is actually wired.
  const root = import.meta.dir.replace(/[\\/]src$/, "")
  const release = await mkdtemp(join(tmpdir(), "hbcn-sdk-format-probe-"))
  const format = { type: "json_schema", schema: {
    type: "object", properties: { items: { type: "array", items: { type: "object" } } },
    required: ["items"], additionalProperties: false,
  }, retryCount: 0 }
  const responseFormat = { type: "json_schema", json_schema: {
    name: "business_result", schema: format.schema, strict: true,
  } }
  const bodies: Record<string, unknown>[] = []
  const provider = Bun.serve({ hostname: "127.0.0.1", port: 0, async fetch(request) {
    if (new URL(request.url).pathname !== "/v1/chat/completions") return new Response(null, { status: 404 })
    bodies.push(await request.json() as Record<string, unknown>)
    const chunk = { id: "offline-format-probe", object: "chat.completion.chunk", created: 1,
      model: "offline", choices: [{ index: 0, delta: { content: '{"items":[]}' }, finish_reason: "stop" }] }
    return new Response(`data: ${JSON.stringify(chunk)}\n\ndata: [DONE]\n\n`,
      { headers: { "Content-Type": "text/event-stream" } })
  } })
  let child: ReturnType<typeof Bun.spawn> | undefined
  let stdout = ""
  let stdoutTask: Promise<void> | undefined
  let stderrTask: Promise<string> | undefined
  try {
    const source = await readFile(join(root, "src/index.ts"), "utf8")
    const agentAnchor = 'name: "业务结构化初判",'
    const promptAnchor = "opencode!.sessions.prompt({ sessionID: session.id, text: prompt })"
    expect(source).toContain(agentAnchor)
    expect(source).toContain(promptAnchor)
    const probe = source.replace(agentAnchor,
      `${agentAnchor}\nrequest: { body: { response_format: ${JSON.stringify(responseFormat)} } },`)
      .replace(promptAnchor,
        `opencode!.sessions.prompt({ sessionID: session.id, text: prompt, format: ${JSON.stringify(format)} } as any)`)
    const build = await Bun.build({ entrypoints: [join(root, "src/index.ts")], outdir: join(release, "dist"),
      target: "bun", plugins: [{ name: "offline-format-probe", setup(builder) {
        builder.onLoad({ filter: /[\\/]src[\\/]index\.ts$/ }, (args) => {
          if (args.path.replaceAll("\\", "/") !== join(root, "src/index.ts").replaceAll("\\", "/")) return
          return { contents: probe, loader: "ts", resolveDir: join(root, "src") }
        })
      } }] })
    expect(build.success).toBe(true)
    await cp(join(root, ".opencode"), join(release, ".opencode"), { recursive: true })
    child = Bun.spawn([process.execPath, "run", "dist/index.js"], { cwd: release, env: {
      ...Bun.env, AI_API_KEY: "offline-probe-key", AI_BASE_URL: `http://127.0.0.1:${provider.port}/v1`,
      AI_MODEL: "deepseek-v4.1-flash", ASSISTANT_RUNTIME_TOKEN: "offline-probe-token",
      ASSISTANT_RUNTIME_PORT: "0", NODE_PATH: "",
    }, stdout: "pipe", stderr: "pipe" })
    const output = child.stdout as ReadableStream<Uint8Array>
    stdoutTask = (async () => {
      const reader = output.getReader()
      const decoder = new TextDecoder()
      try { while (true) { const next = await reader.read(); if (next.done) break; stdout += decoder.decode(next.value) } }
      finally { reader.releaseLock() }
    })()
    stderrTask = new Response(child.stderr as ReadableStream<Uint8Array>).text()
    let port: number | undefined
    for (let i = 0; i < 200 && !port; i++) {
      port = Number(stdout.match(/listening on [^:]+:(\d+)/)?.[1]) || undefined
      if (!port) await Bun.sleep(100)
    }
    expect(port).toBeDefined()
    const result = await fetch(`http://127.0.0.1:${port}/runs`, { method: "POST",
      signal: AbortSignal.timeout(30_000),
      headers: { Authorization: "Bearer offline-probe-token", "Content-Type": "application/json" },
      body: JSON.stringify({ assistant_protocol: 2, mode: "business", operation: "field_resolution",
        message: "offline probe", instructions: "Return JSON only with items array.",
        conversation: [], evidence: [], business_payload: { items: [{ id: "OFFLINE" }] } }),
    })
    expect(result.status).toBe(200)
    expect(await result.text()).toContain('"structured":{"items":[]}')
    expect(bodies).toHaveLength(1)
    // The probe supplies a schema in both plausible interfaces, but the actual
    // SDK session execution emits neither to this provider in this version.
    expect(bodies[0]).not.toHaveProperty("response_format")
    expect(bodies[0]).not.toHaveProperty("format")
  } finally {
    if (child) {
      child.kill("SIGTERM")
      const exit = await Promise.race([child.exited.then(() => true), Bun.sleep(3_000).then(() => false)])
      if (!exit) { child.kill("SIGKILL"); await child.exited }
    }
    await stdoutTask
    await stderrTask
    provider.stop(true)
    await rm(release, { recursive: true, force: true })
  }
}, 60_000)
