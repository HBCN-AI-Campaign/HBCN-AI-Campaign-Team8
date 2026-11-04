import { afterEach, describe, expect, it, vi } from 'vitest'
import { ragApi, RagRequestError } from '@/assistant/ragApi'

afterEach(() => vi.unstubAllGlobals())

describe('RAG content response boundary', () => {
  it('rejects malformed or duplicate document identities instead of reporting a false count',async()=>{
    const fetch=vi.fn().mockResolvedValueOnce(Response.json({documents:[{name:'missing id'}]})).mockResolvedValueOnce(Response.json({documents:[{id:'same'},{id:'same'}]}))
    vi.stubGlobal('fetch',fetch)
    await expect(ragApi.documents()).rejects.toThrow('文件标识无效')
    await expect(ragApi.documents()).rejects.toThrow('重复的文件标识')
  })
  it('validates the accepted upload receipt and preserves duplicate and HTTP failure details',async()=>{
    const fetch=vi.fn().mockResolvedValueOnce(Response.json({document:{id:'doc-1',state:'queued'},created:false},{status:202})).mockResolvedValueOnce(Response.json({document:null},{status:202})).mockResolvedValueOnce(Response.json({detail:'文件超过上传大小限制'},{status:413}))
    vi.stubGlobal('fetch',fetch)
    const file=new File(['isolated fixture'],'fixture.txt',{type:'text/plain'})
    await expect(ragApi.upload(file,'law')).resolves.toMatchObject({created:false,document:{id:'doc-1',state:'queued'}})
    await expect(ragApi.upload(file)).rejects.toThrow('文件标识无效')
    await expect(ragApi.upload(file)).rejects.toEqual(new RagRequestError('文件超过上传大小限制',413))
    expect((fetch.mock.calls[0][1].body as FormData).get('scope')).toBe('law')
  })
  it('keeps public citation locators on their authenticated library route',async()=>{
    const fetch=vi.fn().mockResolvedValue(Response.json({pages:[]}));vi.stubGlobal('fetch',fetch)
    const path='/api/assistant/v1/rag/library/documents/doc-1/content?chunk_id=chunk-1'
    await ragApi.readLocator(path)
    expect(fetch.mock.calls[0][0]).toBe(path)
  })
  it('rejects external source locators before attaching an authorization token',async()=>{
    const fetch=vi.fn();vi.stubGlobal('fetch',fetch)
    await expect(ragApi.readLocator('https://example.com/api/assistant/v1/rag/documents/doc-1/content')).rejects.toThrow('来源地址无效')
    expect(fetch).not.toHaveBeenCalled()
  })
  it('uses the indexed document hash when disabling retrieval',async()=>{
    const fetch=vi.fn().mockResolvedValue(Response.json({document:{id:'doc-1'}}));vi.stubGlobal('fetch',fetch)
    await ragApi.retrievalEnabled({id:'doc-1',sha256:'a'.repeat(64)},false)
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({enabled:false,expected_sha256:'a'.repeat(64)})
  })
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
