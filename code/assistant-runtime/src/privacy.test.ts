import { expect, test } from 'bun:test'
import { parsePrivacy, projectPrivate } from './privacy'

test('private mapping masks tool evidence while preserving routing identities', () => {
  const state = parsePrivacy({ scope: 'case', values: { 'Alice Example': '⟦ENTITY_1⟧', 'Ocean Limited': '⟦ORG_2⟧' } })
  const evidence = { content: 'Alice Example guarantees Ocean Limited.', metadata: { doc_code: 'A' } }
  expect(projectPrivate(state, evidence)).toEqual({ content: '⟦ENTITY_1⟧ guarantees ⟦ORG_2⟧.', metadata: { doc_code: 'A' } })
  expect(projectPrivate(undefined, evidence)).toBe(evidence)
})

test('mapping rejects values that are not privacy aliases', () => {
  expect(() => parsePrivacy({ scope: 'case', values: { Alice: 'unmasked' } })).toThrow()
})

test('privacy mode does not send unmasked image attachments even without known entities', () => {
  const result = projectPrivate({ scope: 'case', values: {} }, { type: 'image', data: 'private-original', mimeType: 'image/png' })
  expect(JSON.stringify(result)).not.toContain('private-original')
  expect(result.type).toBe('text')
})

test('privacy inspects serialized tool evidence and image URLs', () => {
  const state = { scope: 'case', values: { 'Alice Example': '⟦ENTITY_1⟧' } }
  const result = projectPrivate(state, { content: JSON.stringify({
    text: 'Alice Example signed', evidence: [
      { type: 'image', mimeType: 'image/png', data: 'private-signature' },
      { type: 'image_url', image_url: { url: 'https://private.example/signature.png' } },
    ],
  }) })
  expect(result.content).not.toContain('private-signature')
  expect(result.content).not.toContain('private.example')
  expect(JSON.parse(result.content).text).toBe('⟦ENTITY_1⟧ signed')
})
