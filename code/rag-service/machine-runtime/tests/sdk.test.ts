/** Real SDK against a local synthetic model transport, never a business/model accuracy test. */
import { afterAll, beforeAll, expect, test } from 'bun:test'
import { mkdtemp, mkdir, rm } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { tmpdir } from 'node:os'
import { MachineRunner, type RunDiagnostic } from '../src/runner'
import { schemaHashes, type RunInput, type Stage } from '../src/contract'

const values: Record<Stage, unknown> = {
  plan: { intent: 'discrepancy', queries: [{ text: '合成金额差异', family: 'general' }] },
  assessment: { relevant: true, sufficient: false, selected: [1], missing: [] },
  draft: { statements: [{ text: '合成结论', supports: [{ citation: 1, quote: '合成原文' }] }] },
  verification: { checks: [{ segment: 1, verdict: 'supported', supports: [{ citation: 1, quote: '合成原文' }], reason: '合成理由' }] },
}
const calls: Array<{ name: string; mode: unknown; parallel: unknown; input: string }> = []
let runner: MachineRunner
let provider: ReturnType<typeof Bun.serve>
let directory = ''
const diagnostics: RunDiagnostic[] = []
let hangingStarted: (() => void) | undefined
const saved = Object.fromEntries(['AI_API_KEY', 'HOME', 'USERPROFILE', 'OPENCODE_CONFIG_DIR'].map(k => [k, Bun.env[k]]))

beforeAll(async () => {
  directory = resolve(await mkdtemp(join(tmpdir(), 'rag-sdk-synthetic-')))
  await mkdir(join(directory, 'home'), { mode: 0o700 })
  Bun.env.HOME = join(directory, 'home')
  Bun.env.USERPROFILE = Bun.env.HOME
  Bun.env.OPENCODE_CONFIG_DIR = join(directory, 'home', '.config', 'opencode')
  await mkdir(Bun.env.OPENCODE_CONFIG_DIR, { recursive: true })
  Bun.env.AI_API_KEY = 'synthetic-model-key'
  provider = Bun.serve({ hostname: '127.0.0.1', port: 0, async fetch(request) {
    const body = await request.json() as any
    const name = body.tools[0].function.name as string
    const stage = name.replace('submit_rag_', '') as Stage
    const input = JSON.stringify(body.messages)
    calls.push({ name, mode: body.tool_choice, parallel: body.parallel_tool_calls, input })
    if (input.includes('CASE_PROVIDER_FAILURE')) return Response.json({ error: { message: 'Synthetic rate limit', type: 'rate_limit_error' } }, { status: 429 })
    if (input.includes('CASE_HANG')) {
      hangingStarted?.()
      return new Response(new ReadableStream({ start(controller) { controller.enqueue(new TextEncoder().encode(': synthetic wait\n\n')) } }), { headers: { 'Content-Type': 'text/event-stream' } })
    }
    let value = values[stage]
    if (input.includes('CASE_EXTRA_FIELD')) value = { ...(value as object), unexpected: 'must reject, never discard' }
    if (input.includes('CASE_FRAGMENTED')) {
      const fragments = ['', ...JSON.stringify(value).match(/.{1,7}/gu)!]
      const chunks = fragments.map((arguments_, index) => ({ id: 'synthetic', object: 'chat.completion.chunk', choices: [{ index: 0,
        delta: { tool_calls: [{ index: 0, ...(index === 0 ? { id: 'call_fragments', type: 'function' } : {}),
          function: { ...(index === 0 ? { name } : {}), arguments: arguments_ } }] }, finish_reason: null }] }))
      const end = { id: 'synthetic', object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] }
      return new Response([...chunks, end].map(value => `data: ${JSON.stringify(value)}\n\n`).join('') + 'data: [DONE]\n\n',
        { headers: { 'Content-Type': 'text/event-stream' } })
    }
    const toolCall = (index: number) => ({ index, id: `call_synthetic_${index}`, type: 'function', function: { name, arguments: JSON.stringify(value) } })
    const prose = input.includes('CASE_PROSE')
    const duplicate = input.includes('CASE_DUPLICATE')
    const chunk = { id: 'synthetic', object: 'chat.completion.chunk', model: 'synthetic-model',
      choices: [{ index: 0, delta: prose ? { role: 'assistant', content: 'ordinary prose, not a machine result' }
        : { role: 'assistant', tool_calls: duplicate ? [toolCall(0), toolCall(1)] : [toolCall(0)] }, finish_reason: null }] }
    const end = { id: 'synthetic', object: 'chat.completion.chunk', model: 'synthetic-model',
      choices: [{ index: 0, delta: {}, finish_reason: prose ? 'stop' : 'tool_calls' }] }
    return new Response(`data: ${JSON.stringify(chunk)}\n\ndata: ${JSON.stringify(end)}\n\ndata: [DONE]\n\n`, { headers: { 'Content-Type': 'text/event-stream' } })
  } })
  runner = new MachineRunner({ workspace: directory, baseURL: `http://127.0.0.1:${provider.port}/v1`, model: 'synthetic-model',
    diagnostic: item => { diagnostics.push(item) } })
})

afterAll(async () => {
  await runner?.close()
  provider?.stop(true)
  for (const [key, value] of Object.entries(saved)) { if (value === undefined) delete Bun.env[key]; else Bun.env[key] = value }
  if (directory && directory.startsWith(resolve(tmpdir())) && directory.includes('rag-sdk-synthetic-')) await rm(directory, { recursive: true, force: true })
}, 20_000)

function input(stage: Stage, message = '合成测试'): RunInput {
  return { assistant_protocol: 2, machine_protocol: 1, stage, schema_sha256: schemaHashes[stage]!, message,
    instructions: '合成阶段，只提交工具参数', conversation: [], evidence: [{ type: 'rag', id: '1', text: '合成原文', source: 'synthetic.txt' }] }
}

test('four stages use one forced tool each and stop before a second model request', async () => {
  for (const stage of ['plan', 'assessment', 'draft', 'verification'] as const) {
    const before = calls.length
    const result = await runner.run(input(stage), new AbortController().signal)
    expect(result.result).toEqual(values[stage])
    expect(result.model_requests).toBe(1)
    expect(result.stop).toBe('submitted_before_next_request')
    expect(calls.length - before).toBe(1)
    expect(calls.at(-1)?.mode).toEqual({ type: 'function', function: { name: `submit_rag_${stage}` } })
    expect(calls.at(-1)?.parallel).toBeFalse()
    expect(diagnostics.at(-1)).toMatchObject({ stage, outcome: 'accepted', modelRequests: 1, providerStatus: 200,
      toolAttempts: 1, rawInputs: 1, candidates: 1, toolCompleted: true, controlledStop: true })
  }
}, 30_000)

test.each(['CASE_PROSE', 'CASE_DUPLICATE', 'CASE_EXTRA_FIELD'])('%s fails without any repair/retry', async marker => {
    const before = calls.length
    await expect(runner.run(input('assessment', marker), new AbortController().signal)).rejects.toThrow()
    expect(calls.length - before).toBe(1)
}, 20_000)

test('fragmented model tool arguments preserve raw JSON including Chinese text', async () => {
  const result = await runner.run(input('draft', 'CASE_FRAGMENTED'), new AbortController().signal)
  expect(result.result).toEqual(values.draft)
  expect(result.model_requests).toBe(1)
}, 15_000)

test('provider failure is not reissued by the SDK', async () => {
  const before = calls.length
  await expect(runner.run(input('assessment', 'CASE_PROVIDER_FAILURE'), new AbortController().signal)).rejects.toThrow()
  expect(calls.length - before).toBe(1)
  const diagnostic = diagnostics.at(-1)!
  expect(diagnostic.outcome).toBe('rejected')
  expect(diagnostic.providerStatus).toBe(429)
  const serialized = JSON.stringify(diagnostic)
  for (const secret of ['CASE_PROVIDER_FAILURE', 'synthetic-model-key', 'Synthetic rate limit', '合成原文']) expect(serialized).not.toContain(secret)
}, 15_000)

test('concurrent stages remain isolated', async () => {
  const before = calls.length
  const [a, b] = await Promise.all(['assessment', 'draft'].map(stage => runner.run(input(stage as Stage), new AbortController().signal)))
  expect(a!.result).toEqual(values.assessment)
  expect(b!.result).toEqual(values.draft)
  expect(calls.length - before).toBe(2)
}, 20_000)

test('cancel interrupts a running model request and the next run still works', async () => {
  const before = calls.length
  const abort = new AbortController()
  const started = new Promise<void>(resolve => { hangingStarted = resolve })
  const work = runner.run(input('assessment', 'CASE_HANG'), abort.signal)
  work.catch(() => undefined)
  await started
  abort.abort()
  await expect(work).rejects.toThrow()
  expect(calls.length - before).toBe(1)
  const next = await runner.run(input('assessment'), new AbortController().signal)
  expect(next.model_requests).toBe(1)
}, 20_000)
