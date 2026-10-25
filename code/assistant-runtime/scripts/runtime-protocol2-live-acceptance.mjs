import { readFile } from "node:fs/promises"
import { spawn } from "node:child_process"

const root = new URL("..", import.meta.url).pathname.replace(/^\/(\w):/, "$1:")
const envPath = process.argv[2]
const bunPath = process.argv[3]
const port = Number(process.argv[4] || 8094)
const keepAlive = process.argv.includes("--keep")
if (!envPath || !bunPath) throw new Error("usage: node runtime-protocol2-live-acceptance.mjs <env-file> <bun> [port]")

const env = { ...process.env }
const source = await readFile(envPath, "utf8")
for (const line of source.split(/\r?\n/)) {
  const match = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$/)
  if (!match || match[1].startsWith("#")) continue
  env[match[1]] = match[2].replace(/^(['"])(.*)\1$/, "$2")
}
env.AI_MODEL = "deepseek-v4.1-flash"
env.ASSISTANT_RUNTIME_HOST = "127.0.0.1"
env.ASSISTANT_RUNTIME_PORT = String(port)

const child = spawn(bunPath, ["run", "src/index.ts"], {
  cwd: root,
  env,
  detached: keepAlive,
  stdio: keepAlive ? ["ignore", "ignore", "ignore"] : ["ignore", "pipe", "pipe"],
})
let stderr = ""
if (!keepAlive) {
  child.stderr.setEncoding("utf8")
  child.stderr.on("data", (chunk) => { stderr += chunk })
}
const base = `http://127.0.0.1:${port}`
const auth = { Authorization: `Bearer ${env.ASSISTANT_RUNTIME_TOKEN}` }

async function waitForReady() {
  for (let i = 0; i < 80; i += 1) {
    try {
      const response = await fetch(`${base}/readyz`, { headers: auth })
      if (response.status !== 404) return response
    } catch {}
    await new Promise((resolve) => setTimeout(resolve, 250))
  }
  throw new Error(`runtime did not start: ${stderr.slice(-500)}`)
}

try {
  const ready = await waitForReady()
  console.log(`readyz.authenticated.status=${ready.status}`)
  console.log(`readyz.authenticated.body=${await ready.text()}`)
  const anonymous = await fetch(`${base}/readyz`)
  console.log(`readyz.anonymous.status=${anonymous.status}`)

  const response = await fetch(`${base}/runs`, {
    method: "POST",
    headers: { ...auth, "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({
      assistant_protocol: 2,
      message: "请只用一句中文确认运行时已连接。",
      instructions: "简短回答。",
      conversation: [],
      evidence: [],
    }),
  })
  const text = await response.text()
  console.log(`runs.status=${response.status}`)
  console.log(`runs.content_type=${response.headers.get("content-type")}`)
  const result = text.match(/event: assistant_result\ndata: (.+)/)?.[1]
  const answer = result ? JSON.parse(result).answer : null
  console.log(`runs.assistant_result.answer_nonempty=${Boolean(typeof answer === "string" && answer.trim())}`)
  console.log(`runs.assistant_result.answer=${typeof answer === "string" ? answer : "<null>"}`)
} finally {
  if (keepAlive) {
    child.unref()
  } else {
  child.kill("SIGTERM")
  await new Promise((resolve) => child.once("exit", resolve))
  }
}
