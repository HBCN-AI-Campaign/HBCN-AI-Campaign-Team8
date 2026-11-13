import { expect, test } from 'bun:test'
import { mkdtemp, readFile, readdir, rm } from 'node:fs/promises'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { businessToolDiagnostic, createBusinessToolInputCapture, recordBusinessToolFailure } from './business-tool-diagnostic'
import { BUSINESS_RESULT_TOOL } from './business-result'

const event = { data: { executed: false, error: { type: 'tool.execution',
  message: `Invalid arguments for tool "${BUSINESS_RESULT_TOOL}":
- items[0].subrule_results[0].seq: Expected integer, got "PRIVATE_VALUE"
- items[0].status: Expected one of "PRIVATE_CUSTOMER"
- items[0].PRIVATE_FIELD: Expected string

Arguments provided:
{"PRIVATE_CUSTOMER":"FULL_PRIVATE_MATERIAL"}`,
  response: { body: 'PRIVATE_SECRET' } } } }

test('keeps declared field paths and categories without arguments, received values or responses', () => {
  const diagnostic = businessToolDiagnostic(event, BUSINESS_RESULT_TOOL)
  expect(diagnostic?.issues).toEqual([
    { path: 'items[0].subrule_results[0].seq', category: 'expected_integer' },
    { path: 'items[0].status', category: 'enum' },
  ])
  expect(JSON.stringify(diagnostic)).not.toMatch(/PRIVATE|Arguments provided|response|Expected/)
  expect(businessToolDiagnostic(event, 'rag_search')).toBeNull()
})

test('malformed input retains only a category, no input excerpt or arbitrary error message', () => {
  const result = businessToolDiagnostic({ data: { error: { type: 'PRIVATE_TYPE',
    message: 'Malformed tool input\nInput excerpt (first 99 characters): PRIVATE_MATERIAL' } } }, BUSINESS_RESULT_TOOL)
  expect(result).toMatchObject({ type: 'unknown', category: 'invalid_tool_input', issues: [] })
  expect(JSON.stringify(result)).not.toContain('PRIVATE')
  for (const type of ['tool.input-json', 'tool.input-incomplete']) {
    expect(businessToolDiagnostic({ data: { error: { type, message: 'PRIVATE_INPUT' } } }, BUSINESS_RESULT_TOOL))
      .toMatchObject({ type, category: 'invalid_tool_input', issues: [] })
  }
})

test('records only with an explicit private path; unavailable diagnostics never reject execution', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'hbcn-tool-diagnostic-test-'))
  const path = join(directory, 'private.jsonl')
  try {
    await recordBusinessToolFailure(event, BUSINESS_RESULT_TOOL)
    await expect(readFile(path)).rejects.toThrow()
    await recordBusinessToolFailure(event, BUSINESS_RESULT_TOOL, path)
    const content = await readFile(path, 'utf8')
    expect(JSON.parse(content).issues).toHaveLength(2)
    expect(content).not.toMatch(/PRIVATE|FULL_PRIVATE_MATERIAL|Arguments provided/)
    await expect(recordBusinessToolFailure(event, BUSINESS_RESULT_TOOL, join(directory, 'missing/file'))).resolves.toBeUndefined()
  } finally { await rm(directory, { recursive: true, force: true }) }
})

test('raw capture is absent by default and only retains failed submit deltas in order, including Unicode', async () => {
  expect(createBusinessToolInputCapture()).toBeNull()
  const directory = await mkdtemp(join(tmpdir(), 'hbcn-raw-input-test-'))
  try {
    const capture = createBusinessToolInputCapture(directory)!
    capture.start('read', 'read_authorized_evidence')
    capture.delta('read', 'PRIVATE_SOURCE')
    await capture.failed('read')
    capture.start('success', BUSINESS_RESULT_TOOL)
    capture.delta('success', '{"items":[]}')
    capture.discard('success')
    await capture.failed('success')
    expect(await readdir(directory)).toHaveLength(0)
    const chunks = ['{"items":[{"reason":"原件', '金额😀', '","status":pass}]}']
    capture.start('failed', BUSINESS_RESULT_TOOL)
    chunks.forEach(chunk => capture.delta('failed', chunk))
    await capture.failed('failed')
    const files = await readdir(directory)
    expect(files).toHaveLength(2)
    expect(await readFile(join(directory, files.find(name => name.endsWith('.txt'))!), 'utf8')).toBe(chunks.join(''))
    const summary = await readFile(join(directory, files.find(name => name.endsWith('.json'))!), 'utf8')
    expect(JSON.parse(summary).parse.valid).toBe(false)
    expect(summary).not.toMatch(/原件|金额|😀|PRIVATE_SOURCE|reason|status/)
    await capture.failed('failed')
    expect(await readdir(directory)).toHaveLength(2)
  } finally { await rm(directory, { recursive: true, force: true }) }
})

test('concurrent failures join private raw summaries and minimal logs by server-owned IDs', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'hbcn-correlated-input-test-'))
  const path = join(directory, 'minimal.private.jsonl')
  try {
    const contexts = ['A', 'B'].map(key => ({ request_id: 'request-' + key,
      run_id: 'run-' + key, session_id: 'session-' + key, ignored: 'PRIVATE_CONTEXT' }))
    await Promise.all(contexts.map(async (context, index) => {
      const callID = 'call-' + index
      const capture = createBusinessToolInputCapture(directory, context)!
      capture.start(callID, BUSINESS_RESULT_TOOL)
      capture.delta(callID, '{"reason":"PRIVATE_ARGUMENT_' + index + '","status":fail}')
      await capture.failed(callID)
      await recordBusinessToolFailure({ data: { id: callID, executed: false,
        error: { type: 'tool.input-json', message: 'PRIVATE_ERROR_BODY' } } }, BUSINESS_RESULT_TOOL, path, context)
    }))
    const rows = (await readFile(path, 'utf8')).trim().split('\n').map(line => JSON.parse(line))
    expect(rows).toHaveLength(2)
    const files = (await readdir(directory)).filter(name => name.endsWith('.summary.private.json'))
    expect(files).toHaveLength(2)
    for (const name of files) {
      const summary = JSON.parse(await readFile(join(directory, name), 'utf8'))
      const index = Number(summary.tool_call_id.slice('call-'.length))
      const context = contexts[index]
      expect(summary).toMatchObject({ request_id: context.request_id, run_id: context.run_id,
        session_id: context.session_id, tool_call_id: 'call-' + index, parse: { valid: false } })
      const row = rows.find(item => item.tool_call_id === summary.tool_call_id)
      expect(row).toMatchObject({ request_id: summary.request_id, run_id: summary.run_id,
        session_id: summary.session_id, type: 'tool.input-json', executed: false })
      const raw = await readFile(join(directory, name.replace('.summary.private.json', '.raw.private.txt')), 'utf8')
      expect(raw).toContain('PRIVATE_ARGUMENT_' + index)
      expect(JSON.stringify([summary, row])).not.toMatch(/PRIVATE|ignored|reason|status/)
    }
  } finally { await rm(directory, { recursive: true, force: true }) }
})

test('complete input replaces deltas and cannot create a capture for another tool or discarded call', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'hbcn-ended-input-test-'))
  try {
    const capture = createBusinessToolInputCapture(directory)!
    const raw = '{"items":[{"reason":"完整原句😀","status":fail}]}'
    capture.start('read', 'read_authorized_evidence')
    capture.end('read', raw)
    await capture.failed('read')
    capture.start('success', BUSINESS_RESULT_TOOL)
    capture.end('success', raw)
    capture.discard('success')
    capture.end('success', raw)
    await capture.failed('success')
    expect(await readdir(directory)).toHaveLength(0)
    capture.start('failed', BUSINESS_RESULT_TOOL)
    capture.delta('failed', raw.slice(0, 13))
    capture.end('failed', raw)
    await capture.failed('failed')
    const files = await readdir(directory)
    expect(files).toHaveLength(2)
    expect(await readFile(join(directory, files.find(name => name.endsWith('.txt'))!), 'utf8')).toBe(raw)
    const summary = JSON.parse(await readFile(join(directory, files.find(name => name.endsWith('.json'))!), 'utf8'))
    expect(summary.chars).toBe(raw.length)
    expect(summary.parse.valid).toBe(false)
  } finally { await rm(directory, { recursive: true, force: true }) }
})
