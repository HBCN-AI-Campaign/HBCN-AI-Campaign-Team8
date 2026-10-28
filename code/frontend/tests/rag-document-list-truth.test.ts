// Offline response fixtures verify that an invalid reply never means an empty library.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ragApi } from '@/assistant/ragApi'

afterEach(() => vi.unstubAllGlobals())

describe('RAG document list response truth', () => {
  it('accepts an explicitly empty list', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ documents: [] }))))
    await expect(ragApi.documents()).resolves.toEqual([])
  })

  it('keeps returned document records', async () => {
    const documents = [{ id: 'fixture-document', name: 'Offline fixture' }]
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ documents }))))
    await expect(ragApi.documents()).resolves.toEqual(documents)
  })

  it.each([{}, null, [], { documents: null }, { documents: {} }])('rejects a missing or malformed list: %j', async (payload) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(payload))))
    await expect(ragApi.documents()).rejects.toThrow('文档列表格式无效')
  })

  it('preserves a service failure instead of returning an empty list', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: '知识库服务未配置' }), { status: 503 })))
    await expect(ragApi.documents()).rejects.toThrow('知识库服务未配置')
  })
})
