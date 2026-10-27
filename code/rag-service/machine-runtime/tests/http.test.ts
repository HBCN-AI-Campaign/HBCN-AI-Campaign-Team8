/** Real sockets + child runtime, synthetic model transport. No paid API calls. */
import { afterAll, beforeAll, expect, test } from 'bun:test'
import { randomBytes } from 'node:crypto'
import { resolve } from 'node:path'
import { schemaHashes } from '../src/contract'

let child: ReturnType<typeof Bun.spawn>
let provider: ReturnType<typeof Bun.serve>
let url = ''
let requests = 0
const token = randomBytes(32).toString('hex')
const headers = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }
const payload = (question = '合成金额问题') => ({ assistant_protocol: 2, machine_protocol: 1, stage: 'assessment',
  schema_sha256: schemaHashes.assessment, message: question, instructions: '合成指引', conversation: [],
  evidence: [{ type: 'rag', id: '1', text: '合成原文', source: 'synthetic.txt' }] })
let began: (() => void) | undefined

beforeAll(async () => {
  provider = Bun.serve({ hostname: '127.0.0.1', port: 0, async fetch(request) {
    const body = await request.json() as any
    requests++
    if (JSON.stringify(body.messages).includes('CASE_TIMEOUT')) {
      began?.()
      return new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode(': wait\n\n')) } }), { headers: { 'Content-Type': 'text/event-stream' } })
    }
    const args = { relevant: true, sufficient: false, selected: [1], missing: [] }
    const chunk = { id: 'synthetic', object: 'chat.completion.chunk', choices: [{ index: 0,
      delta: { role: 'assistant', content: JSON.stringify(args) }, finish_reason: null }] }
    const end = { id: 'synthetic', object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] }
    return new Response(`data: ${JSON.stringify(chunk)}\n\ndata: ${JSON.stringify(end)}\n\ndata: [DONE]\n\n`, { headers: { 'Content-Type': 'text/event-stream' } })
  } })
  child = Bun.spawn([process.execPath, 'run', resolve(import.meta.dir, '../src/server.ts')], { cwd: resolve(import.meta.dir, '..'), stdout: 'pipe', stderr: 'pipe', env: {
    ...Bun.env, AI_API_KEY: 'synthetic-key', AI_MODEL: 'synthetic-model', AI_BASE_URL: `http://127.0.0.1:${provider.port}/v1`,
    RAG_MACHINE_RUNTIME_TOKEN: token, RAG_MACHINE_RUNTIME_HOST: '127.0.0.1', RAG_MACHINE_RUNTIME_PORT: '0',
    RAG_MACHINE_TIMEOUT_MS: '6000', RAG_MACHINE_MAX_CONCURRENT: '1',
    RAG_MACHINE_OUTPUT_MODE: 'json_schema',
  } })
  const reader = (child.stdout as ReadableStream<Uint8Array>).getReader()
  let output = ''
  try {
    for (;;) {
      const part = await reader.read()
      output += new TextDecoder().decode(part.value)
      const match = output.match(/listening on (127\.0\.0\.1:\d+)/)
      if (match) { url = `http://${match[1]}`; break }
      if (part.done) throw new Error(`Synthetic runtime exited: ${await new Response(child.stderr as ReadableStream<Uint8Array>).text()}`)
    }
  } finally { reader.releaseLock() }
}, 15_000)

afterAll(async () => {
  child?.kill('SIGTERM')
  if (child) await child.exited
  provider?.stop(true)
}, 20_000)

test('auth, schema mismatch, legacy route and body budget do not invoke the model', async () => {
  expect((await fetch(url + '/readyz')).status).toBe(401)
  const ready = await fetch(url + '/readyz', { headers })
  expect(ready.status).toBe(200)
  const identity = await ready.json() as any
  expect(identity.stage_schemas).toEqual(schemaHashes)
  expect(identity.output_mode).toBe('json_schema')
  expect((await fetch(url + '/runs', { method: 'POST', headers, body: '{}' })).status).toBe(404)
  for (const body of [{ ...payload(), schema_sha256: 'old' }, { ...payload(), unexpected: true }, { ...payload(), machine_protocol: true }]) {
    expect((await fetch(url + '/rag/runs', { method: 'POST', headers, body: JSON.stringify(body) })).status).toBe(422)
  }
  expect((await fetch(url + '/rag/runs', { method: 'POST', headers, body: 'x'.repeat(250_001) })).status).toBe(413)
  expect(requests).toBe(0)
})

test('valid HTTP stage has one dedicated terminal and one model request', async () => {
  const before = requests
  const response = await fetch(url + '/rag/runs', { method: 'POST', headers, body: JSON.stringify(payload()) })
  expect(response.status).toBe(200)
  const events = (await response.text()).split('\n').filter(line => line.startsWith('data:')).map(line => JSON.parse(line.slice(5)))
  expect(events).toHaveLength(1)
  expect(events[0].event).toBe('rag_result')
  expect(events[0].model_requests).toBe(1)
  expect(events[0].result.selected).toEqual([1])
  expect(requests - before).toBe(1)
}, 12_000)

test('timeout retains admission until cleanup, sends error and recovers', async () => {
  const started = new Promise<void>(resolve => { began = resolve })
  const waiting = fetch(url + '/rag/runs', { method: 'POST', headers, body: JSON.stringify(payload('CASE_TIMEOUT')) }).then(response => response.text())
  await started
  const busy = await fetch(url + '/rag/runs', { method: 'POST', headers, body: JSON.stringify(payload()) })
  expect(busy.status).toBe(429)
  const text = await waiting
  expect(text).toContain('"event":"rag_error"')
  expect(text).toContain('"code":"runtime_timeout"')
  expect(text).not.toContain('rag_result')
  const next = await fetch(url + '/rag/runs', { method: 'POST', headers, body: JSON.stringify(payload()) })
  expect(await next.text()).toContain('"event":"rag_result"')
}, 15_000)
