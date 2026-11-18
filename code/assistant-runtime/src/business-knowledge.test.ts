import {afterEach, expect, spyOn, test} from 'bun:test'
import {businessKnowledgeTool} from './rag-tools'
import {createExternalReceipts} from './business-evidence'
import {parseKnowledge, type KnowledgeConfig} from './knowledge-mode'
const id = '11111111-1111-4111-8111-111111111111', sha = 'a'.repeat(64)
const shared: KnowledgeConfig = {base_url: 'http://shared.test', headers: {Authorization: 'fixture'},
  library: 'shared', owner_id: null, scope: 'all', documents: [{document_id: id, content_sha256: sha}]}
const personal: KnowledgeConfig = {base_url: 'http://private.test', headers: {Authorization: 'private', 'X-RAG-Namespace': 'u_'+'a'.repeat(32)},
  library: 'personal', owner_id: 7, scope: 'all', documents: [], shared}
let mock: ReturnType<typeof spyOn>
afterEach(() => mock?.mockRestore())
const headers = {'X-RAG-Contract-Version': '1.2.0'}
function mockFetch(fn: (...args: Parameters<typeof fetch>) => ReturnType<typeof fetch>) {
  return spyOn(globalThis, 'fetch').mockImplementation(Object.assign(fn, {preconnect: fetch.preconnect}))
}
test('frozen personal grant retains its owner and allowed UUID versions', () => {
  expect(parseKnowledge(personal)).toMatchObject({owner_id: 7, documents: [], shared: {library: 'shared', documents: shared.documents}})
})
test('empty personal library does not invoke providers and shared sources receive exact business receipts', async () => {
  mock = mockFetch(async url => {
    expect(String(url)).not.toContain('private.test')
    return Response.json(String(url).endsWith('/query') ? {scope: 'all', evidence: [{document_id: id,
      document_name: '公共规则', content: '原文依据', page: 1, metadata: {scope: 'law'}}]}
      : {document: {id, sha256: sha, state: 'ready', retrievable: true}}, {headers})
  })
  const receipts = createExternalReceipts('request', {task_id: 5, task_version: 'v1'})
  const result = await businessKnowledgeTool(personal, {query: '业务规定'}, receipts, 'call')
  expect(JSON.parse(result.content).passages).toHaveLength(1)
  expect(receipts.sources[0]).toMatchObject({library: 'shared', owner_id: null, content_sha256: sha, document_id: id, scope: 'law'})
})
test('personal isolation failure does not block shared retrieval', async () => {
  mock = mockFetch(async url => {
    if (String(url).includes('private.test')) throw new Error('namespace unavailable')
    return Response.json(String(url).endsWith('/query') ? {scope: 'all', evidence: [{document_id: id,
      document_name: '公共规则', content: '独立公共原文', page: 1, metadata: {scope: 'business_rules'}}]}
      : {document: {id, sha256: sha, state: 'ready', retrievable: true}}, {headers})
  })
  const receipts = createExternalReceipts('request', {task_id: 5, task_version: 'v1'})
  const result = JSON.parse((await businessKnowledgeTool({...personal, documents: shared.documents}, {query: '业务规定'}, receipts, 'call')).content)
  expect(result.warnings.join('')).toContain('本人个人')
  expect(receipts.sources).toHaveLength(1)
  expect(receipts.sources[0].library).toBe('shared')
})
test('authorized personal namespace produces owner-bound receipts alongside shared sources', async () => {
  mock = mockFetch(async url => {
    const privateLibrary = String(url).includes('private.test')
    const responseHeaders = {...headers, ...(privateLibrary ? {'X-RAG-Namespace': personal.headers['X-RAG-Namespace'], 'X-RAG-Namespace-Contract': 'personal-pg-v1'} : {})}
    return Response.json(String(url).endsWith('/namespace') ? {contract: 'personal-pg-v1'}
      : String(url).endsWith('/query') ? {scope: 'all', evidence: [{document_id: id,
        document_name: privateLibrary ? '本人原文' : '公共原文', content: '真实证据片段', page: 1, metadata: {scope: 'law'}}]}
      : {document: {id, sha256: sha, state: 'ready', retrievable: true}}, {headers: responseHeaders})
  })
  const receipts = createExternalReceipts('request', {task_id: 5, task_version: 'v1'})
  await businessKnowledgeTool({...personal, documents: shared.documents}, {query: '业务规定'}, receipts, 'call')
  expect(receipts.sources.map(source => [source.library, source.owner_id, source.content_sha256])).toEqual([
    ['personal', 7, sha], ['shared', null, sha]])
})
test('withdrawn shared metadata cannot be reused as a successful source', async () => {
  mock = mockFetch(async url => Response.json(String(url).endsWith('/query') ? {scope: 'all', evidence: [{document_id: id,
    document_name: '已撤下', content: '旧索引原文', metadata: {scope: 'law'}}]}
    : {document: {id, sha256: sha, state: 'withdrawn', retrievable: false}}, {headers}))
  const receipts = createExternalReceipts('request', {task_id: 5, task_version: 'v1'})
  await businessKnowledgeTool(shared, {query: '业务规定'}, receipts, 'call')
  expect(receipts.sources).toEqual([])
})
