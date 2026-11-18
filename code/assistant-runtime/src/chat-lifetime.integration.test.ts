import { expect, test } from 'bun:test'
import { join } from 'node:path'

test('chat deadline, heartbeat, quick return and cancellation use the same runtime pool', async () => {
  const root = join(import.meta.dir, '..')
  const child = Bun.spawn([process.execPath, 'run', '--preload', './src/fixtures/chat-lifetime.preload.ts', 'src/index.ts'], {
    cwd: root, env: { ...Bun.env, AI_API_KEY: 'offline-fixture', AI_BASE_URL: 'http://127.0.0.1:1/v1',
      AI_MODEL: 'deepseek-v4.1-flash', ASSISTANT_RUNTIME_TOKEN: 'offline-token',
      ASSISTANT_RUNTIME_HOST: '127.0.0.1', ASSISTANT_RUNTIME_PORT: '0',
      ASSISTANT_RUNTIME_MAX_CONCURRENT_RUNS: '1', AI_REQUEST_TIMEOUT_MS: '3600000',
      PKULAW_MCP_TOKEN: '', RAG_BASE_URL: '', RAG_SERVICE_TOKEN: '' }, stdout: 'pipe', stderr: 'pipe',
  })
  let stdout = '', stderr = ''
  const output = (async () => { for await (const chunk of child.stdout) stdout += new TextDecoder().decode(chunk) })()
  const errors = (async () => { for await (const chunk of child.stderr) stderr += new TextDecoder().decode(chunk) })()
  try {
    const startup = Date.now()
    while (!stdout.includes('listening on') && child.exitCode === null && Date.now() - startup < 120_000) await Bun.sleep(100)
    const port = Number(stdout.match(/listening on [^:]+:(\d+)/)?.[1])
    expect(port, stdout + stderr).toBeGreaterThan(0)
    const base = `http://127.0.0.1:${port}`
    const headers = { Authorization: 'Bearer offline-token', 'Content-Type': 'application/json' }
    const ready = async () => (await fetch(base + '/readyz', { headers })).json() as Promise<any>
    const waitForMarker = async (marker: string) => {
      const end = Date.now() + 3000
      while (!stdout.includes(marker) && Date.now() < end) await Bun.sleep(20)
      expect(stdout).toContain(marker)
    }
    const run = (message: string, signal?: AbortSignal) => fetch(base + '/runs', { method: 'POST', headers, signal,
      body: JSON.stringify({ assistant_protocol: 2, message, instructions: '', conversation: [], evidence: [] }) })
    expect((await ready()).request_timeout_ms).toBe(3_600_000)
    const response = await run('SILENT_TIMEOUT')
    const body = await response.text()
    expect(body).toContain(': heartbeat\n\n')
    expect(body).toContain('OpenCode agent run timed out')
    expect(body).toContain('"answer":null')
    await waitForMarker('FIXTURE interrupt mock-1')
    await waitForMarker('FIXTURE remove mock-1')
    expect((await ready()).execution_pool.active).toBe(0)
    const start = Date.now()
    const fast = await (await run('FAST_RESULT')).text()
    expect(fast).toContain('Offline quick answer.')
    expect(fast).not.toContain('timed out')
    expect(Date.now() - start).toBeLessThan(1500)
    const cancel = new AbortController()
    const cancelled = await run('SILENT_CANCEL', cancel.signal)
    await cancelled.body!.getReader().read()
    cancel.abort()
    const end = Date.now() + 3000
    while (Date.now() < end && (await ready()).execution_pool.active !== 0) await Bun.sleep(20)
    expect((await ready()).execution_pool.active).toBe(0)
    await waitForMarker('FIXTURE interrupt mock-3')
    await waitForMarker('FIXTURE remove mock-3')
  } finally {
    child.kill()
    await child.exited
    await Promise.all([output, errors])
  }
}, 180_000)
