import { describe, expect, test } from 'bun:test'
import { parseRun, readBody, schemaHashes, toolSchema, validResult } from '../src/contract'

const fixture = () => ({ assistant_protocol: 2, machine_protocol: 1, stage: 'assessment', schema_sha256: schemaHashes.assessment,
  message: '合成金额问题', instructions: '合成指引', conversation: [],
  evidence: [{ type: 'rag', id: '1', text: '合成原文', source: 'synthetic.txt', page: null }] })
const result = () => ({ relevant: true, sufficient: false, selected: [1], missing: [] })

describe('strict machine boundary', () => {
  test('does not silently trim or reinterpret caller input', () => {
    expect(parseRun(fixture())).not.toBeNull()
    for (const change of [{ machine_protocol: true }, { stage: 'unknown' }, { schema_sha256: 'old' }, { unexpected: 'ignored?' },
      { message: '😀'.repeat(4_001) }, { conversation: Array(13).fill({ role: 'user', content: 'x' }) },
      { evidence: Array(21).fill(fixture().evidence[0]) }, { evidence: [{ ...fixture().evidence[0], id: '2' }] }]) {
      expect(parseRun({ ...fixture(), ...change })).toBeNull()
    }
  })

  test('Ajv preserves values and rejects coercion, unknown fields and limits', () => {
    const original = result()
    const before = JSON.stringify(original)
    expect(validResult('assessment', original)).toBeTrue()
    expect(JSON.stringify(original)).toBe(before)
    for (const change of [{ sufficient: 'false' }, { selected: [true] }, { selected: ['1'] }, { unknown: 'keep visible' },
      { selected: Array(21).fill(1) }, { relevant: undefined }, { relevant: null }]) {
      const value = { ...result(), ...change }
      const snapshot = JSON.stringify(value)
      expect(validResult('assessment', value)).toBeFalse()
      expect(JSON.stringify(value)).toBe(snapshot)
    }
    expect(toolSchema('assessment')['~standard'].validate({ ...result(), unknown: true })).toHaveProperty('issues')
  })

  test('all stage schemas and reference constraints stay distinct', () => {
    const draft = { statements: [{ text: '合成结论', supports: [{ citation: 1, quote: '合成原文' }] }] }
    expect(validResult('draft', draft)).toBeTrue()
    expect(validResult('draft', { statements: [{ ...draft.statements[0], supports: [{ citation: 0, quote: '合成原文' }] }] })).toBeFalse()
    expect(validResult('verification', { checks: [{ segment: 1, verdict: 'supported', reason: '合成理由', supports: [] }] })).toBeTrue()
    expect(validResult('plan', { intent: 'rule', queries: [] })).toBeTrue()
    expect(validResult('assessment', draft)).toBeFalse()
  })

  test('body byte budget and cancellation close the reader', async () => {
    const tooLarge = new Request('http://localhost/rag/runs', { method: 'POST', body: 'a'.repeat(250_001) })
    await expect(readBody(tooLarge)).rejects.toBeInstanceOf(RangeError)
    const abort = new AbortController()
    let cancelled = false
    const body = new ReadableStream<Uint8Array>({ start(controller) { controller.enqueue(new TextEncoder().encode('{')) }, cancel() { cancelled = true } })
    const request = new Request('http://localhost/rag/runs', { method: 'POST', body, duplex: 'half' } as RequestInit)
    const reading = readBody(request, abort.signal)
    abort.abort()
    await expect(reading).rejects.toThrow()
    expect(cancelled).toBeTrue()
  })
})
