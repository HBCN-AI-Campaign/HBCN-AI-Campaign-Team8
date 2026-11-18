import { expect, test } from 'bun:test'
import { Schema, SchemaRepresentation } from 'effect'
import { businessResultSchema } from './business-result'

// Decode real tool arguments against the exported JSON Schema using the
// installed SDK's schema library. This does not start a host or call a model.
const decode = Schema.decodeUnknownSync(SchemaRepresentation.fromJsonSchemaDocument({
  dialect: 'draft-2020-12', schema: businessResultSchema, definitions: {},
}) as Schema.Codec<unknown>) // JSON-only checks have no runtime service requirements.
const rule = { id: 'R42S07', status: 'needs_review', reason: 'Synthetic evidence gap' }
const subrule = { seq: 7, status: 'needs_review', reason: 'Synthetic missing evidence', evidence_refs: [] }
const receipt = (subrules: unknown[]) => ({ items: [{ ...rule, subrule_results: subrules }] })

test('keeps optional common missing-source metadata while accepting legacy rule arguments', () => {
  const value = { items: [{ ...rule, review_issue: 'missing_evidence',
    summary_issue_key: 'CONTRACT-1:reverse-terms', summary_issue_reason: '缺少合同通用条款，相关检查暂无法完成。' }] }
  expect(decode(value)).toEqual(value)
  expect(decode({ items: [rule] })).toEqual({ items: [rule] })
  expect(decode({ items: [{ ...rule, summary_issue_key: null, summary_issue_reason: null }] })).toEqual({
    items: [{ ...rule, summary_issue_key: null, summary_issue_reason: null }],
  })
})

test('preserves nonconsecutive source sequences, each status and full evidence objects', () => {
  const refs = [{ doc_code: 'SYNTHETIC-DOC', page: 2, text: 'Full synthetic source quote', bbox: null },
    'source-reference', { external_source_ref: 'EXT-synthetic-1', page: 3, text: 'Retrieved excerpt' }]
  const value = receipt(['pass', 'fail', 'needs_review', 'not_applicable'].map((status, index) => ({
    ...subrule, seq: [2, 7, 9, 14][index], status, evidence_refs: refs,
  })))
  expect(decode(JSON.parse(JSON.stringify(value)))).toEqual(value)
})

test('a rule without subrules still accepts an absent or empty subrule array', () => {
  expect(decode({ items: [rule] })).toEqual({ items: [rule] })
  expect(decode(receipt([]))).toEqual(receipt([]))
})

test('rejects missing child fields instead of advertising arbitrary objects as valid results', () => {
  for (const field of ['seq', 'status', 'reason', 'evidence_refs']) {
    const value: Record<string, unknown> = { ...subrule }
    delete value[field]
    expect(() => decode(receipt([value]))).toThrow()
  }
  expect(() => decode(receipt([{}]))).toThrow()
})

test('rejects malformed child types, invented states and empty reasons', () => {
  for (const change of [
    { seq: '7' }, { seq: true }, { seq: 7.5 }, { status: 'unknown' },
    { reason: '' }, { reason: null }, { evidence_refs: {} }, { evidence_refs: [7] },
  ]) expect(() => decode(receipt([{ ...subrule, ...change }]))).toThrow()
})
