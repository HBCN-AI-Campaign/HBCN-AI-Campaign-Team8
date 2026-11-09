import { afterEach, expect, spyOn, test } from 'bun:test'
import { knowledgePermissions, parseKnowledge, searchKnowledge, type KnowledgeConfig, type KnowledgeState } from './knowledge-mode'

const config: KnowledgeConfig = { base_url: 'http://private.test', library: 'personal', scope: 'law',
  headers: { Authorization: 'Bearer private-token', 'X-RAG-Namespace': 'u_' + 'a'.repeat(32) } }
const state = (): KnowledgeState => ({ evidence: [], failed: false, searches: 0 })
const headers = { 'X-RAG-Namespace': config.headers['X-RAG-Namespace'], 'X-RAG-Namespace-Contract': 'personal-pg-v1', 'X-RAG-Contract-Version': '1.2.0' }
const passage = { document_id: 'doc-1', document_name: '测试制度', content: '条件须满足', page: 2, metadata: { scope: 'law', chunk_id: 'chunk-1' } }
let mock: ReturnType<typeof spyOn>
afterEach(() => mock?.mockRestore())
function mockFetch(fn: (...args: Parameters<typeof fetch>) => ReturnType<typeof fetch>) {
  return spyOn(globalThis, 'fetch').mockImplementation(Object.assign(fn, { preconnect: fetch.preconnect }))
}

test('knowledge-only has only one allowed tool and rejects incomplete personal identity', () => {
  expect(knowledgePermissions.filter(p => p.effect === 'allow').map(p => p.action)).toEqual(['rag_search'])
  expect(parseKnowledge({ ...config, headers: { Authorization: 'Bearer token' } })).toBeNull()
  expect(parseKnowledge({ ...config, scope: 'task_documents' })).toBeNull()
})

test('verifies namespace before querying, preserves scope and assigns stable citations', async () => {
  const seen: Array<{url:string;body?:string}> = []
  mock = mockFetch(async (url, init) => {
    seen.push({ url: String(url), body: init?.body as string })
    return Response.json(String(url).endsWith('/namespace') ? { contract: 'personal-pg-v1' }
      : { scope: 'law', evidence: [passage], warnings: [] }, { headers })
  })
  const a = state(), b = state()
  const result = await searchKnowledge(config, a, '制度问题', 4)
  await searchKnowledge(config, a, '追问', 4)
  await searchKnowledge(config, b, '另一个并发会话', 4)
  expect(seen[0].url).toEndWith('/namespace')
  expect(JSON.parse(seen[1].body!)).toEqual({ query: '制度问题', scope: 'law', top_k: 4 })
  expect(a.evidence).toHaveLength(1)
  expect(b.evidence[0].reference_id).toBe('E1')
  expect(result.content).toContain('E1')
  expect(result.content).not.toMatch(/private-token|private.test|u_aaaa/)
})

test('old service without namespace proof cannot receive a query or trigger shared fallback', async () => {
  mock = spyOn(globalThis, 'fetch').mockResolvedValue(Response.json({ contract: 'personal-pg-v1' }))
  const s = state()
  await expect(searchKnowledge(config, s, '问题', 4)).rejects.toThrow('未取得可引用依据')
  expect(mock).toHaveBeenCalledTimes(1)
  expect(s.failed).toBe(true)
  expect(s.evidence).toEqual([])
})

test('wrong classification is rejected before model receives any passage', async () => {
  mock = mockFetch(async url => Response.json(String(url).endsWith('/namespace')
    ? { contract: 'personal-pg-v1' } : { scope: 'law', evidence: [passage, { ...passage, metadata: { scope: 'project_design' } }] }, { headers }))
  const s = state()
  await expect(searchKnowledge(config, s, '问题', 4)).rejects.toThrow('未取得可引用依据')
  expect(s.evidence).toEqual([])
})

test('empty result is an explicit evidence gap', async () => {
  mock = mockFetch(async url => Response.json(String(url).endsWith('/namespace')
    ? { contract: 'personal-pg-v1' } : { scope: 'law', evidence: [] }, { headers }))
  const result = await searchKnowledge(config, state(), '问题', 4)
  expect(result.content).toContain('本轮未查到原文')
})

test('all classifications reads the real nested pgvector metadata from the query contract', async () => {
  mock = mockFetch(async url => Response.json(String(url).endsWith('/namespace')
    ? { contract: 'personal-pg-v1' } : { scope: 'all', evidence: [{ ...passage,
      metadata: { chunk_id: 'real-chunk', metadata: { scope: 'law', filename: '法规.pdf' } } }] }, { headers }))
  const s = state()
  await searchKnowledge({ ...config, scope: 'all' }, s, '问题', 4)
  expect(s.evidence[0]).toMatchObject({ scope: 'law', reference_id: 'E1', chunk_id: 'real-chunk' })
})

test('additional chat retrieval continues after existing task citation numbers', async () => {
  mock = mockFetch(async url => Response.json(String(url).endsWith('/namespace')
    ? { contract: 'personal-pg-v1' } : { scope: 'law', evidence: [passage] }, { headers }))
  const s = { ...state(), referenceOffset: 3 }
  await searchKnowledge(config, s, '追问', 4)
  await searchKnowledge(config, s, '同一片段追问', 4)
  expect(s.evidence).toHaveLength(1)
  expect(s.evidence[0].reference_id).toBe('E4')
})
