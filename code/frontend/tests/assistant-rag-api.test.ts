import { afterEach, describe, expect, it, vi } from 'vitest'
import { ragApi } from '@/assistant/ragApi'

afterEach(() => vi.unstubAllGlobals())

describe('RAG content response boundary', () => {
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
