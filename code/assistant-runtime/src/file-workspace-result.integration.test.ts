import { expect, test } from 'bun:test'

function stream(delta: unknown, finish = 'stop') {
  return new Response(`data: ${JSON.stringify({ id: 'workspace-result', object: 'chat.completion.chunk', created: 1,
    model: 'test-model', choices: [{ index: 0, delta, finish_reason: finish }] })}\n\ndata: [DONE]\n\n`,
  { headers: { 'Content-Type': 'text/event-stream' } })
}

test.each(['read_business', 'read_file'] as const)('real SDK delivers %s result and terminal tool event to the model', async action => {
  let output = '', errors = '', requests = 0, modelMessages = ''
  const operation = action === 'read_business' ? { action, section: 'directory' } : { action, file_id: 'synthetic-file' }
  const callback = Bun.serve({ hostname: '127.0.0.1', port: 0, async fetch(request) {
    expect(request.headers.get('authorization')).toBe('Bearer synthetic-workspace-secret')
    expect(await request.json()).toEqual(operation)
    return Response.json({ task_code: 'SYNTHETIC', source_marker: 'SYNTHETIC-BUSINESS-SOURCE', documents: 110 })
  } })
  const model = Bun.serve({ hostname: '127.0.0.1', port: 0, async fetch(request) {
    const body = await request.json() as { messages: unknown[] }
    requests++
    if (requests === 1) return stream({ tool_calls: [{ index: 0, id: 'synthetic-business-read', type: 'function',
      function: { name: 'file_workspace', arguments: JSON.stringify(operation) } }] }, 'tool_calls')
    modelMessages = JSON.stringify(body.messages)
    return stream({ content: modelMessages.includes('SYNTHETIC-BUSINESS-SOURCE') ? 'SYNTHETIC-DELIVERED' : 'SYNTHETIC-MISSING' })
  } })
  const child = Bun.spawn([process.execPath, 'run', 'src/index.ts'], { cwd: import.meta.dir.replace(/[\\/]src$/, ''),
    env: { ...Bun.env, AI_API_KEY: 'isolated-test', AI_BASE_URL: `http://127.0.0.1:${model.port}/v1`,
      AI_MODEL: 'deepseek-v4.1-flash', ASSISTANT_RUNTIME_TOKEN: 'synthetic-runtime', ASSISTANT_RUNTIME_PORT: '0',
      AI_REQUEST_TIMEOUT_MS: '20000', PKULAW_MCP_TOKEN: '', RAG_BASE_URL: '', RAG_SERVICE_TOKEN: '', NODE_PATH: '' },
    stdout: 'pipe', stderr: 'pipe' })
  const consume = async (reader: ReadableStream<Uint8Array>, append: (value: string) => void) => {
    for await (const chunk of reader) append(new TextDecoder().decode(chunk))
  }
  const out = consume(child.stdout, value => { output += value }), err = consume(child.stderr, value => { errors += value })
  try {
    const started = Date.now()
    while (!output.match(/listening on [^:]+:(\d+)/) && Date.now() - started < 20000) await Bun.sleep(100)
    const port = output.match(/listening on [^:]+:(\d+)/)?.[1]
    expect(port, output + '\n' + errors).toBeDefined()
    const response = await fetch(`http://127.0.0.1:${port}/runs`, { method: 'POST', headers: {
      Authorization: 'Bearer synthetic-runtime', 'Content-Type': 'application/json' }, body: JSON.stringify({
      assistant_protocol: 2, message: 'Read synthetic directory', instructions: '', conversation: [], evidence: [],
      workspace: { url: `http://127.0.0.1:${callback.port}/execute`, token: 'synthetic-workspace-secret', task_code: 'SYNTHETIC', files: [] },
    }) })
    expect(response.status).toBe(200)
    const result = await response.text()
    expect(modelMessages).toContain('SYNTHETIC-BUSINESS-SOURCE')
    expect(result).toContain('"name":"file_workspace","status":"completed"')
    expect(result).toContain('SYNTHETIC-DELIVERED')
    expect(requests).toBe(2)
  } finally {
    child.kill(); await child.exited; await Promise.all([out, err]); await callback.stop(true); await model.stop(true)
  }
}, 60000)
