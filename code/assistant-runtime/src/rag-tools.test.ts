import {afterEach, expect, spyOn, test} from 'bun:test'
import {ragDocumentTool} from './rag-tools'
import {type KnowledgeConfig, type KnowledgeState} from './knowledge-mode'
const id = '11111111-1111-4111-8111-111111111111', hidden = '22222222-2222-4222-8222-222222222222'
const sha = 'a'.repeat(64)
const doc = {id, name: '名单.xlsx', sha256: sha, scope: 'law', state: 'ready', retrievable: true, chunk_count: 2}
const config: KnowledgeConfig = {base_url: 'http://shared.test', headers: {Authorization: 'fixture'}, library: 'shared', scope: 'all',
  documents: [{document_id: id, content_sha256: sha}]}
const state = (): KnowledgeState => ({evidence: [], failed: false, searches: 0})
let mock: ReturnType<typeof spyOn>
afterEach(() => mock?.mockRestore())
function mockFetch(fn: (...args: Parameters<typeof fetch>) => ReturnType<typeof fetch>) {
  return spyOn(globalThis, 'fetch').mockImplementation(Object.assign(fn, {preconnect: fetch.preconnect}))
}
test('directory reads metadata without embedding and excludes unpublished copies', async () => {
  mock = mockFetch(async url => {
    expect(String(url)).toEndWith('/api/v1/documents')
    return Response.json({documents: [doc, {...doc, id: hidden}]}, {headers: {'X-RAG-Contract-Version': '1.2.0'}})
  })
  const result = JSON.parse((await ragDocumentTool(config, state(), {action: 'directory', query: '名单'})).content)
  expect(result.documents.map((doc: any) => doc.document_id)).toEqual([id])
  expect(mock).toHaveBeenCalledTimes(1)
  await expect(ragDocumentTool(config, state(), {action: 'read', document_id: hidden})).rejects.toThrow('授权范围')
})
test('reading original text uses stable UUID/version/page citations without query calls', async () => {
  const s = state()
  mock = mockFetch(async url => {
    return Response.json(String(url).endsWith('/content') ? {document: doc, pages: [{page: 2, text: '名单原文'}]} : {document: doc},
      {headers: {'X-RAG-Contract-Version': '1.2.0'}})
  })
  await ragDocumentTool(config, s, {action: 'read', document_id: id})
  expect(s.evidence[0]).toMatchObject({document_id: id, content_sha256: sha, page: 2, library: 'shared', text: '名单原文', reference_id: 'E1'})
  expect(mock).toHaveBeenCalledTimes(2)
})
test('document search uses existing filtered retrieval and rejects a different version', async () => {
  mock = mockFetch(async (url, init) => {
    if (String(url).endsWith('/retrievals')) {
      expect(JSON.parse(String(init?.body)).document_ids).toEqual([id])
      return Response.json({scope: 'law', sources: [{document_id: id, content_sha256: 'b'.repeat(64), content: '其他版本', metadata: {scope: 'law'}}]},
        {headers: {'X-RAG-Contract-Version': '1.2.0'}})
    }
    return Response.json({document: doc}, {headers: {'X-RAG-Contract-Version': '1.2.0'}})
  })
  await expect(ragDocumentTool(config, state(), {action: 'search', document_id: id, query: '名单'})).rejects.toThrow('未取得可引用依据')
})
