import { expect, test } from 'bun:test'
import { resolve } from 'node:path'

test('real SDK continues truncated and partial submissions, preserves sessions and isolates concurrent runs', async () => {
  const requests = new Map<string, number>()
  const submissions = new Map<string, number>()
  const budgets: number[] = []
  const resultTool = 'submit_business_review_result'
  const chunk = (delta: object, finish: string) => new Response(
    `data: ${JSON.stringify({ id: 'synthetic', object: 'chat.completion.chunk', created: 1,
      model: 'deepseek-v4.1-flash', choices: [{ index: 0, delta, finish_reason: finish }] })}\n\ndata: [DONE]\n\n`,
    { headers: { 'Content-Type': 'text/event-stream' } })
  const cases = ['SPLIT', 'TRUNCATED', 'EARLY_STOP', 'NO_PROGRESS']
  const provider = Bun.serve({ hostname: '127.0.0.1', port: 0, async fetch(request) {
    const body = await request.json() as any
    const text = JSON.stringify(body.messages)
    const name = cases.find(name => text.includes(`OFFLINE_${name}`))!
    expect(name).toBeDefined()
    const count = (requests.get(name) || 0) + 1
    requests.set(name, count)
    budgets.push(body.max_tokens ?? body.max_completion_tokens)
    if (text.includes('business_result_accepted')) return chunk({ content: 'All results delivered.' }, 'stop')
    if (name === 'NO_PROGRESS' && count > 1 || name === 'EARLY_STOP' && count === 2) {
      return chunk({ content: 'Synthetic premature acknowledgement.' }, 'stop')
    }
    if (name === 'TRUNCATED' && count === 1) {
      return chunk({ tool_calls: [{ index: 0, id: 'cut', type: 'function',
        function: { name: resultTool, arguments: '{"items":[{"id":' } }] }, 'length')
    }
    const prior = body.messages.filter((m: any) => m.role === 'tool')
    const receipts = prior.map((m: any) => String(m.content))
    const firstSubmitted = receipts.some((value: string) => value.includes('business_result_partial'))
    if (firstSubmitted) expect(receipts.join('\n')).toContain(`${name}-B`)
    if (name === 'TRUNCATED' && count === 2) expect(text).toMatch(/output token limit|smaller/i)
    if (name === 'EARLY_STOP' && count === 3) expect(text).toContain('本批尚未完成')
    const id = `${name}-${firstSubmitted ? 'B' : 'A'}`
    submissions.set(name, (submissions.get(name) || 0) + 1)
    return chunk({ tool_calls: [{ index: 0, id: `${name}-${count}`, type: 'function',
      function: { name: resultTool, arguments: JSON.stringify({ items: [{ id, status: 'needs_review',
        reason: `Synthetic finding ${id}`, risk_level: 'medium', review_issue: 'missing_evidence', evidence_refs: [] }] }) } }] }, 'tool_calls')
  } })
  const root = resolve(import.meta.dir, '..')
  const child = Bun.spawn([process.execPath, 'run', 'src/index.ts'], { cwd: root, env: {
    ...Bun.env, AI_API_KEY: 'offline-key', AI_BASE_URL: `http://127.0.0.1:${provider.port}/v1`,
    AI_MODEL: 'deepseek-v4.1-flash', ASSISTANT_RUNTIME_TOKEN: 'offline-token',
    ASSISTANT_RUNTIME_HOST: '127.0.0.1', ASSISTANT_RUNTIME_PORT: '0',
    ASSISTANT_RUNTIME_MAX_CONCURRENT_RUNS: '2', PKULAW_MCP_TOKEN: '', RAG_BASE_URL: '',
    RAG_SERVICE_TOKEN: '', NODE_PATH: '', ASSISTANT_TOOL_DIAGNOSTICS_PATH: '', ASSISTANT_TOOL_RAW_DIAGNOSTICS_DIR: '',
  }, stdout: 'pipe', stderr: 'pipe' })
  let stdout = '', stderr = ''
  const output = (async () => { for await (const c of child.stdout) stdout += new TextDecoder().decode(c) })()
  const errors = (async () => { for await (const c of child.stderr) stderr += new TextDecoder().decode(c) })()
  try {
    let port = 0
    const start = Date.now()
    while (!port && Date.now() - start < 20_000) {
      port = Number(stdout.match(/listening on [^:]+:(\d+)/)?.[1]) || 0
      if (!port) await Bun.sleep(100)
    }
    expect(port, stderr).toBeGreaterThan(0)
    await Promise.all(cases.map(async name => {
      const response = await fetch(`http://127.0.0.1:${port}/runs`, { method: 'POST',
        signal: AbortSignal.timeout(40_000),
        headers: { Authorization: 'Bearer offline-token', 'Content-Type': 'application/json' },
        body: JSON.stringify({ assistant_protocol: 2, mode: 'business', operation: 'rule_review',
          message: 'Offline delivery regression', instructions: `OFFLINE_${name}`,
          evidence: [], conversation: [], business_payload: { task_id: name,
            items: [{ id: `${name}-A` }, { id: `${name}-B` }] } }) })
      expect(response.status).toBe(200)
      const sse = await response.text()
      const events = sse.split(/\r?\n/).filter(l => l.startsWith('data:')).map(l => JSON.parse(l.slice(5)))
      const result = events.find(e => e.event === 'assistant_result')
      expect(result.structured.items.map((item: any) => item.id)).toEqual(
        name === 'NO_PROGRESS' ? [`${name}-A`] : [`${name}-A`, `${name}-B`])
      if (name === 'NO_PROGRESS') {
        expect(events.some(e => e.event === 'warning')).toBe(true)
        expect(requests.get(name)).toBe(3)
      }
      const admission = events.find(e => e.trace?.runtime_event === 'admission').trace
      expect(admission.capacity).toBe(2)
      expect(admission.active).toBeLessThanOrEqual(2)
    }))
    for (const name of ['SPLIT', 'TRUNCATED', 'EARLY_STOP']) expect(submissions.get(name)).toBe(2)
    expect(submissions.get('NO_PROGRESS')).toBe(1)
    expect(budgets.every(value => value > 32_000)).toBe(true)
  } finally {
    child.kill('SIGTERM')
    if (!await Promise.race([child.exited.then(() => true), Bun.sleep(3_000).then(() => false)])) {
      child.kill('SIGKILL'); await child.exited
    }
    await output; await errors
    provider.stop(true)
  }
}, 60_000)
