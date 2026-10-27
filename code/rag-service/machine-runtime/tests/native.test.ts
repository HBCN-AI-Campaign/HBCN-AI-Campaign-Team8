/** Native provider JSON Schema through the real SDK; model transport is synthetic. */
import { beforeAll, afterAll, test, expect } from 'bun:test'
import { mkdtemp, mkdir, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { MachineRunner } from '../src/runner'
import { schemaHashes, stageSchema, type Stage, type RunInput } from '../src/contract'

const values: Record<Stage, unknown> = {
  plan: { intent: 'rule', queries: [{ text: '合成金额差异', family: 'general' }] },
  assessment: { relevant: true, sufficient: false, selected: [1], missing: [] },
  draft: { statements: [{ text: '合成结论', supports: [{ citation: 1, quote: '合成原文' }] }] },
  verification: { checks: [{ segment: 1, verdict: 'supported', supports: [{ citation: 1, quote: '合成原文' }], reason: '合成理由' }] },
}
let runner: MachineRunner, provider: ReturnType<typeof Bun.serve>, directory = '', requests = 0
const bodies: any[] = []
const saved = Object.fromEntries(['AI_API_KEY', 'HOME', 'USERPROFILE', 'OPENCODE_CONFIG_DIR'].map(k => [k, Bun.env[k]]))
beforeAll(async () => {
  directory = resolve(await mkdtemp(join(tmpdir(), 'rag-native-synthetic-')))
  Bun.env.HOME = join(directory, 'home'); Bun.env.USERPROFILE = Bun.env.HOME
  Bun.env.OPENCODE_CONFIG_DIR = join(directory, 'home', '.config', 'opencode')
  await mkdir(Bun.env.OPENCODE_CONFIG_DIR, { recursive: true })
  Bun.env.AI_API_KEY = 'synthetic-key'
  provider = Bun.serve({ hostname: '127.0.0.1', port: 0, async fetch(request) {
    requests++
    const body = await request.json() as any; bodies.push(body)
    const stage = body.response_format.json_schema.name.replace('submit_rag_', '') as Stage
    const input = JSON.stringify(body.messages)
    if (input.includes('CASE_UNSUPPORTED')) return Response.json({ error: { message: 'Synthetic schema not supported' } }, { status: 400 })
    let raw = JSON.stringify(values[stage])
    if (input.includes('CASE_EXTRA_BRACE')) raw += '}'
    if (input.includes('CASE_FENCE')) raw = '```json\n' + raw + '\n```'
    if (input.includes('CASE_EXTRA_FIELD')) raw = JSON.stringify({ ...(values[stage] as object), unexpected: true })
    if (input.includes('CASE_PROSE')) raw = 'plain synthetic prose'
    const chunks = raw.match(/.{1,7}/gsu)!.map(content => ({ id: 'synthetic', object: 'chat.completion.chunk',
      choices: [{ index: 0, delta: { content }, finish_reason: null }] }))
    const end = { id: 'synthetic', object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason: input.includes('CASE_TRUNCATED') ? 'length' : 'stop' }] }
    return new Response([...chunks, end].map(x => `data: ${JSON.stringify(x)}\n\n`).join('') + 'data: [DONE]\n\n',
      { headers: { 'Content-Type': 'text/event-stream' } })
  } })
  runner = new MachineRunner({ workspace: directory, baseURL: `http://127.0.0.1:${provider.port}/v1`, model: 'synthetic', outputMode: 'json_schema' })
})
afterAll(async () => {
  await runner?.close(); provider?.stop(true)
  for (const [key, value] of Object.entries(saved)) { if (value === undefined) delete Bun.env[key]; else Bun.env[key] = value }
  if (directory.startsWith(resolve(tmpdir())) && directory.includes('rag-native-synthetic-')) await rm(directory, { recursive: true, force: true })
}, 20_000)
const input = (stage: Stage, message = '合成测试'): RunInput => ({ assistant_protocol: 2, machine_protocol: 1, stage,
  schema_sha256: schemaHashes[stage]!, message, instructions: '仅输出JSON，合成测试', conversation: [], evidence: [] })

test('four native schema stages finish naturally with no tool and one request', async () => {
  for (const stage of ['plan', 'assessment', 'draft', 'verification'] as const) {
    const before = requests
    const result = await runner.run(input(stage), new AbortController().signal)
    expect(result).toEqual({ result: values[stage], model_requests: 1, stop: 'completed' })
    expect(requests - before).toBe(1)
    expect(bodies.at(-1).response_format).toEqual({ type: 'json_schema', json_schema: {
      name: `submit_rag_${stage}`, strict: true, schema: stageSchema(stage) } })
    expect(bodies.at(-1)).not.toHaveProperty('tools')
    expect(bodies.at(-1)).not.toHaveProperty('tool_choice')
  }
}, 20_000)

test.each(['CASE_EXTRA_BRACE', 'CASE_FENCE', 'CASE_EXTRA_FIELD', 'CASE_PROSE', 'CASE_UNSUPPORTED', 'CASE_TRUNCATED'])('%s cannot trigger a repair or tool fallback', async marker => {
  const before = requests
  await expect(runner.run(input('assessment', marker), new AbortController().signal)).rejects.toThrow()
  expect(requests - before).toBe(1)
}, 15_000)
