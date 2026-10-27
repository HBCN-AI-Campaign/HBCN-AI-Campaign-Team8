import { timingSafeEqual } from 'node:crypto'
import { mkdtemp, mkdir, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { ASSISTANT_PROTOCOL, PROTOCOL, MAX_BODY, StageError, parseRun, readBody, schemaHashes } from './contract'
import { MachineRunner } from './runner'

for (const key of ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy']) delete Bun.env[key]
Bun.env.NO_PROXY = '*'
Bun.env.no_proxy = '*'
const integer = (value: string | undefined, fallback: number, min: number, max: number) => {
  const n = Number(value)
  return value !== undefined && Number.isInteger(n) && n >= min && n <= max ? n : fallback
}
const token = Bun.env.RAG_MACHINE_RUNTIME_TOKEN || ''
const timeoutMs = integer(Bun.env.RAG_MACHINE_TIMEOUT_MS, 90_000, 1_000, 240_000)
const limit = integer(Bun.env.RAG_MACHINE_MAX_CONCURRENT, 2, 1, 16)
const model = Bun.env.AI_MODEL || ''
const baseURL = Bun.env.AI_BASE_URL || ''
const configured = Boolean(token && model && baseURL && Bun.env.AI_API_KEY)
const outputMode = Bun.env.RAG_MACHINE_OUTPUT_MODE || 'json_schema'
if (outputMode !== 'tools' && outputMode !== 'json_schema') throw new Error('Invalid RAG_MACHINE_OUTPUT_MODE')
const root = resolve(await mkdtemp(join(tmpdir(), 'hbcn-rag-machine-')))
const home = join(root, 'home')
await mkdir(home, { mode: 0o700 })
// The child process never reads the interactive user's model configuration.
Bun.env.HOME = home
Bun.env.USERPROFILE = home
Bun.env.OPENCODE_CONFIG_DIR = join(home, '.config', 'opencode')
await mkdir(Bun.env.OPENCODE_CONFIG_DIR, { recursive: true, mode: 0o700 })
const runner = new MachineRunner({ workspace: root, baseURL, model, outputMode,
  diagnostic: value => console.log(JSON.stringify({ event: 'rag_machine_diagnostic', ...value })) })
const active = new Set<AbortController>()
const authorized = (request: Request) => {
  const value = Buffer.from(request.headers.get('authorization')?.replace(/^Bearer\s+/i, '') || '')
  const expected = Buffer.from(token)
  return expected.length > 0 && value.length === expected.length && timingSafeEqual(value, expected)
}
const identity = () => ({ status: configured ? 'ready' : 'unconfigured', configured, assistant_protocol: ASSISTANT_PROTOCOL,
  machine_protocol: PROTOCOL, stage_schemas: schemaHashes, runtime: '@opencode/sdk@2.0.32', output_mode: outputMode, model: model || null })

const server = Bun.serve({ hostname: Bun.env.RAG_MACHINE_RUNTIME_HOST || '127.0.0.1',
  port: integer(Bun.env.RAG_MACHINE_RUNTIME_PORT, 8094, 0, 65535), idleTimeout: 255,
  async fetch(request) {
    const url = new URL(request.url)
    if (url.pathname === '/healthz' && request.method === 'GET') return Response.json({ status: 'ok', configured, machine_protocol: PROTOCOL })
    if (!authorized(request)) return Response.json({ detail: 'Unauthorized' }, { status: 401 })
    if (url.pathname === '/readyz' && request.method === 'GET') return Response.json(identity(), { status: configured ? 200 : 503 })
    if (url.pathname !== '/rag/runs' || request.method !== 'POST') return Response.json({ detail: 'Not found' }, { status: 404 })
    if (!configured) return Response.json({ detail: 'Machine runtime not configured' }, { status: 503 })
    if (active.size >= limit) return Response.json({ detail: 'Machine runtime busy' }, { status: 429 })
    if (Number(request.headers.get('content-length')) > MAX_BODY) return Response.json({ detail: 'Request too large' }, { status: 413 })
    const abort = new AbortController()
    active.add(abort)
    const timer = setTimeout(() => abort.abort('runtime_timeout'), timeoutMs)
    const disconnected = () => abort.abort('execution_incomplete')
    request.signal.addEventListener('abort', disconnected, { once: true })
    const release = () => { clearTimeout(timer); request.signal.removeEventListener('abort', disconnected); active.delete(abort) }
    let input
    try { input = parseRun(await readBody(request, abort.signal)) }
    catch (error) { release(); return Response.json({ detail: 'Invalid machine request' }, { status: abort.signal.aborted ? 408 : error instanceof RangeError ? 413 : 422 }) }
    if (!input || abort.signal.aborted) { release(); return Response.json({ detail: 'Invalid machine request' }, { status: 422 }) }
    const parsed = input
    return new Response(new ReadableStream<Uint8Array>({
      async start(controller) {
        const send = (event: string, value: Record<string, unknown>) => {
          try { controller.enqueue(new TextEncoder().encode(`event: ${event}\ndata: ${JSON.stringify({ event, ...value })}\n\n`)) } catch { /* client disconnected */ }
        }
        try {
          const result = await runner.run(parsed, abort.signal)
          if (abort.signal.aborted) throw new StageError(abort.signal.reason === 'runtime_timeout' ? 'runtime_timeout' : 'execution_incomplete')
          send('rag_result', { machine_protocol: PROTOCOL, stage: parsed.stage, schema_sha256: parsed.schema_sha256, ...result })
        } catch (error) {
          const code = abort.signal.aborted ? (abort.signal.reason === 'runtime_timeout' ? 'runtime_timeout' : 'execution_incomplete')
            : error instanceof StageError ? error.code : 'runtime_request_failed'
          send('rag_error', { code })
        } finally { release(); try { controller.close() } catch { /* stream closed */ } }
      },
      cancel() { abort.abort('execution_incomplete') },
    }), { headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no' } })
  },
})
console.log(`RAG machine runtime listening on ${server.hostname}:${server.port}`)
let stopping = false
async function shutdown() {
  if (stopping) return
  stopping = true
  server.stop(true)
  for (const abort of active) abort.abort('execution_incomplete')
  await runner.close()
  // mkdtemp returned this absolute directory; never operate on its parent.
  if (root.startsWith(resolve(tmpdir()) + '\\') || root.startsWith(resolve(tmpdir()) + '/')) {
    if (!root.includes('hbcn-rag-machine-')) throw new Error('Unexpected runtime directory')
    await rm(root, { recursive: true, force: true })
  }
}
process.on('SIGTERM', () => void shutdown())
process.on('SIGINT', () => void shutdown())
