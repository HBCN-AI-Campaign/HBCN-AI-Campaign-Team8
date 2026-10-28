import { afterEach, describe, expect, it, vi } from 'vitest'
import { ragApi } from '@/assistant/ragApi'

afterEach(() => vi.unstubAllGlobals())

describe('RAG content response boundary', () => {
  it('sends the selected knowledge scope with retrieval requests', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ sources: [], evidence_status: 'insufficient' }), { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await ragApi.retrieval('法规问题', 'law')
    const request = fetchMock.mock.calls[0][1] as RequestInit
    expect(JSON.parse(String(request.body))).toMatchObject({ query: '法规问题', scope: 'law', top_k: 6 })
  })

  it('keeps real page numbers and refuses malformed text or invented page numbers', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
      pages: [null, 'bad page', { page: 7, text: '实际原文' }, { page: 0, text: 123 }],
    }), { status: 200 })))
    const result = await ragApi.content('document-1')
    expect(result.pages).toEqual([
      { page: 7, text: '实际原文' }, { page: undefined, text: undefined },
    ])
  })

  it('keeps missing quality pages unknown and preserves the document identity', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({
      document: { id: 'document-1' }, pages: { unexpected: true },
    }), { status: 200 })))
    const result = await ragApi.quality('document-1')
    expect(result.document.id).toBe('document-1')
    expect(result.pages).toBeUndefined()
  })
})
