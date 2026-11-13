import { expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'

const source = readFileSync(new URL('./index.ts', import.meta.url), 'utf8')
const transpiler = new Bun.Transpiler({ loader: 'ts' })
function fragment(start: string, end: string) {
  const first = source.indexOf(start), last = source.indexOf(end, first)
  if (first < 0 || last < 0) throw Error('Actual runtime fragment missing')
  return transpiler.transformSync(source.slice(first, last))
}
const expected = ['pkulaw-law-search_search_article', 'pkulaw-law-search_get_article']
const directory = 'authorized-location'
const readiness = fragment('async function waitForMcpCatalog(', 'function sendSse(')

async function scenario(state: (time: number) => string, tools: (time: number) => string[], matchingLocation = true) {
  let time = 0, polls = 0
  const host = { mcp: { list: async () => { polls++; return { data: [{ name: 'pkulaw-law-search', status: { status: state(time) } }] } } } }
  const readers = new Map([[matchingLocation ? directory : 'other-location', async () => tools(time).map(id => ({ id }))]])
  const result = await runInNewContext(readiness + '\nwaitForMcpCatalog(host, directory, serverName, expected, readers, 500)', {
    host, directory, serverName: 'pkulaw-law-search', expected, readers, resolve: (value: string) => value,
    Date: { now: () => time }, sleep: async (milliseconds: number) => { time += milliseconds }, setTimeout, clearTimeout,
  })
  return { result, time, polls }
}

test('first session waits for connection and delayed local tool registration', async () => {
  const { result, time } = await scenario(time => time < 100 ? 'pending' : 'connected', time => time < 300 ? [] : expected)
  expect(result.status).toBe('ready')
  expect(result.missing).toEqual([])
  expect(time).toBe(300)
})

test('failed, needs_auth and disabled return immediately without reading tools', async () => {
  for (const status of ['failed', 'needs_auth', 'disabled']) {
    const { result, time, polls } = await scenario(() => status, () => { throw Error('Must not read tools') })
    expect(result.status).toBe(status)
    expect(time).toBe(0)
    expect(polls).toBe(1)
  }
})

test('pending and partial catalogs time out without blocking independent work', async () => {
  const pending = await scenario(() => 'pending', () => [])
  expect(pending.result.status).toBe('timeout')
  expect(pending.time).toBe(500)
  const partial = await scenario(() => 'connected', () => [expected[0]!])
  expect(partial.result.status).toBe('timeout')
  expect(partial.result.missing).toEqual([expected[1]])
})

test('a tool registry from another location never satisfies readiness', async () => {
  const { result } = await scenario(() => 'connected', () => expected, false)
  expect(result.status).toBe('timeout')
  expect(result.missing).toEqual(expected)
})

for (const hung of ['mcp', 'tools']) test(`never-settling ${hung} read is bounded by the remaining deadline`, async () => {
  let time = 0
  const timers: number[] = [], cleared: unknown[] = []
  const never = () => new Promise<any>(() => {})
  const host = { mcp: { list: hung === 'mcp' ? never : async () => {
    // The first read consumed 400 of the same 500ms budget.
    time = 400
    return { data: [{ name: 'pkulaw-law-search', status: { status: 'connected' } }] }
  } } }
  const readers = new Map([[directory, never]])
  const result = await runInNewContext(readiness + '\nwaitForMcpCatalog(host, directory, serverName, expected, readers, 500)', {
    host, directory, serverName: 'pkulaw-law-search', expected, readers, resolve: (value: string) => value,
    Date: { now: () => time }, sleep: async () => { throw Error('Hung read must time out first') },
    setTimeout: (callback: () => void, milliseconds: number) => { timers.push(milliseconds); return setTimeout(callback, milliseconds) },
    clearTimeout: (timer: ReturnType<typeof setTimeout>) => { cleared.push(timer); clearTimeout(timer) },
  })
  expect(result.status).toBe('timeout')
  expect(result.missing).toEqual(expected)
  expect(timers).toEqual(hung === 'mcp' ? [500] : [500, 100])
  expect(cleared.length).toBe(timers.length)
})

test('rejected SDK reads return fixed diagnostics without provider details', async () => {
  const result = await runInNewContext(readiness + '\nwaitForMcpCatalog(host, directory, serverName, expected, readers, 500)', {
    host: { mcp: { list: async () => { throw Error('synthetic private upstream message') } } },
    directory, serverName: 'pkulaw-law-search', expected, readers: new Map(),
    resolve: (value: string) => value, Date, sleep: async () => {}, setTimeout, clearTimeout,
  })
  expect(result).toEqual({ status: 'unavailable', missing: expected })
})

function pluginFactory() {
  return runInNewContext(fragment('function runtimePlugin(', 'function getHost()') + '\nruntimePlugin', {
    Plugin: { define: (plugin: unknown) => plugin }, resolve: (value: string) => value,
    BUSINESS_RESULT_TOOL: 'submit_business_review_result', businessResultSchema: {},
    WORKSPACE_TOOL: 'file_workspace', workspaceInput: {}, EVIDENCE_TOOL: 'read_authorized_evidence', RAG_TOOL: 'rag_search', PUBLIC_FX_TOOL: 'read_public_fx_reference',
  })
}
const pluginContext = (name = directory) => ({ location: { directory: name },
  tool: { list: async () => expected.map(id => ({ id })), hook: async () => ({}), transform: async () => ({}) } })

test('SDK plugin cleanup removes its reader and late cleanup preserves a replacement', async () => {
  const factory = pluginFactory(), readers = new Map()
  const firstCleanup = await factory(readers).setup(pluginContext())
  const old = readers.get(directory)
  const secondCleanup = await factory(readers).setup(pluginContext())
  const replacement = readers.get(directory)
  expect(replacement).not.toBe(old)
  firstCleanup()
  expect(readers.get(directory)).toBe(replacement)
  secondCleanup()
  expect(readers.has(directory)).toBe(false)
})

test('a reader cleaned up while awaiting cannot establish readiness', async () => {
  let time = 0
  const readers = new Map<string, () => Promise<{ id: string }[]>>()
  readers.set(directory, async () => { readers.delete(directory); return expected.map(id => ({ id })) })
  const result = await runInNewContext(readiness + '\nwaitForMcpCatalog(host, directory, serverName, expected, readers, 200)', {
    host: { mcp: { list: async () => ({ data: [{ name: 'pkulaw-law-search', status: { status: 'connected' } }] }) } },
    directory, serverName: 'pkulaw-law-search', expected, readers, resolve: (value: string) => value,
    Date: { now: () => time }, sleep: async (milliseconds: number) => { time += milliseconds }, setTimeout, clearTimeout,
  })
  expect(result.status).toBe('timeout')
})

test('actual getHost failure cleanup and reconstruction use separate reader registries', async () => {
  const createPlugin = pluginFactory(), registries: Map<string, unknown>[] = []
  let creations = 0, closes = 0
  const get = runInNewContext(fragment('function getHost()', 'async function waitForMcpCatalog(') + '\ngetHost', {
    hostPromise: undefined, configured: () => true, workspace: directory,
    providerID: 'synthetic', modelID: 'deepseek-v4.1-flash', providerModels: () => ({}),
    baseURL: 'https://synthetic.invalid', BUSINESS_RESULT_TOOL: 'submit_business_review_result',
    RAG_TOOL: 'rag_search', EVIDENCE_TOOL: 'read_authorized_evidence', PKULAW_SERVER: 'pkulaw-law-search',
    PKULAW_URL: 'https://synthetic.invalid/mcp', pkulawToken: 'synthetic', permissions: [], businessPermissions: [],
    runtimePlugin: (readers: Map<string, unknown>) => { registries.push(readers); return createPlugin(readers) },
    waitForMcpCatalog: async () => ({ status: 'ready', missing: [] }),
    OpenCode: { create: async ({ plugins }: any) => {
      const first = ++creations === 1
      const cleanup = await plugins[0].setup(pluginContext())
      return { mcp: { add: async () => { if (first) throw Error('synthetic add failure') } },
        close: async () => { closes++; cleanup() } }
    } }, console: { warn() {} },
  })
  await expect(get()).rejects.toThrow('synthetic add failure')
  expect(registries[0]!.size).toBe(0)
  const rebuilt = await get()
  expect(registries[1]).not.toBe(registries[0])
  expect(registries[1]!.has(directory)).toBe(true)
  await rebuilt.close()
  expect(registries[1]!.size).toBe(0)
  expect(closes).toBe(2)
})
