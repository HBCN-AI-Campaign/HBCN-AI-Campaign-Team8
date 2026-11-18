// Per-run policy; never mutate the shared SDK host or accept scope from the model.
export type SourcePolicy = 'auto' | 'knowledge_only'
export type KnowledgeScope = 'all' | 'law' | 'business_rules' | 'project_design'
export type KnowledgeConfig = {
  base_url: string; headers: Record<string, string>; library: 'personal' | 'shared'; scope: KnowledgeScope
  shared?: KnowledgeConfig
  unavailable?: boolean
  owner_id?: number | null
  warnings?: string[]
  documents?: Array<{document_id: string; content_sha256: string; [key: string]: any}>
}
export type KnowledgeEvidence = {
  id: string; reference_id: string; text: string; source: string; document_id: string
  chunk_id: string | null; page: number | null; scope: string
  library?: 'personal' | 'shared'; content_sha256?: string
  owner_id?: number | null
}
export type KnowledgeState = { evidence: KnowledgeEvidence[]; failed: boolean; searches: number; referenceOffset?: number; personalAccessed?: boolean; directoryRead?: boolean }
export const knowledgePermissions = [
  { action: '*', resource: '*', effect: 'deny' },
  { action: 'read_authorized_evidence', resource: '*', effect: 'deny' },
  { action: 'pkulaw-law-search_search_article', resource: '*', effect: 'deny' },
  { action: 'pkulaw-law-search_get_article', resource: '*', effect: 'deny' },
  { action: 'rag_search', resource: '*', effect: 'allow' },
] as const

export function parseKnowledge(value: unknown): KnowledgeConfig | null {
  if (!value || typeof value !== 'object') return null
  const v = value as KnowledgeConfig
  if (!['personal', 'shared'].includes(v.library) || !['all', 'law', 'business_rules', 'project_design'].includes(v.scope)) return null
  if (typeof v.base_url !== 'string' || !/^https?:\/\//.test(v.base_url) || !v.headers || typeof v.headers.Authorization !== 'string') return null
  if (v.library === 'personal' && !/^u_[a-f0-9]{32}$/.test(v.headers['X-RAG-Namespace'] || '')) return null
  // Keep only server-owned credential headers; nothing is returned to the model.
  const shared = v.shared ? parseKnowledge({ ...v.shared, shared: undefined }) : null
  return { base_url: v.base_url.replace(/\/+$/, ''), library: v.library, scope: v.scope,
    ...(shared?.library === 'shared' ? { shared } : {}),
    ...(v.unavailable === true ? {unavailable: true} : {}),
    ...(Array.isArray(v.documents) ? {documents: v.documents} : {}),
    ...(v.owner_id === null || Number.isInteger(v.owner_id) ? {owner_id: v.owner_id} : {}),
    ...(Array.isArray(v.warnings) ? {warnings: v.warnings.filter(w => typeof w === 'string')} : {}),
    headers: { Authorization: v.headers.Authorization, Accept: 'application/json',
      ...(v.library === 'personal' ? { 'X-RAG-Namespace': v.headers['X-RAG-Namespace'] } : {}) } }
}

export function verifyResponse(response: Response, config: KnowledgeConfig) {
  if (!response.ok) throw new Error(`Knowledge base returned ${response.status}`)
  if (!/^1\.(?:[2-9]|[1-9][0-9]+)\.[0-9]+$/.test(response.headers.get('X-RAG-Contract-Version') || '')) throw new Error('Knowledge contract is incompatible')
  if (config.library === 'personal' && (response.headers.get('X-RAG-Namespace') !== config.headers['X-RAG-Namespace']
    || response.headers.get('X-RAG-Namespace-Contract') !== 'personal-pg-v1')) throw new Error('Personal knowledge isolation was not confirmed')
}

export async function searchKnowledge(config: KnowledgeConfig, state: KnowledgeState, query: string, topK: number, documentId?: string, expectedSha?: string) {
  if (config.unavailable) throw new Error('公共知识库目录本轮未取得；不能据此认定文件不存在。')
  if (config.documents && !config.documents.some(doc => doc.retrievable !== false && (!doc.state || doc.state === 'ready'))) return {content: JSON.stringify({query, evidence: [], warnings: [], note: '本轮该库没有已冻结的可用资料；仍可使用其他授权库。'}), metadata: {result_count: 0}}
  state.searches++
  if (!query.trim() || query.length > 4000) throw new Error('Knowledge query must contain 1–4000 characters')
  const signal = AbortSignal.timeout(30_000)
  try {
    if (config.library === 'personal') {
      const handshake = await fetch(config.base_url + '/api/v1/namespace', { headers: config.headers, signal })
      verifyResponse(handshake, config)
      if ((await handshake.json() as { contract?: string }).contract !== 'personal-pg-v1') throw new Error('Personal knowledge contract is incompatible')
    }
    const response = await fetch(config.base_url + (documentId ? '/api/v1/retrievals' : '/api/v1/query'), {
      method: 'POST', headers: { ...config.headers, 'Content-Type': 'application/json' }, signal,
      body: JSON.stringify({ query, scope: config.scope, top_k: Math.min(8, Math.max(1, topK)),
        ...(documentId ? {document_ids: [documentId], sources: ['knowledge_base'], purpose: 'reference'} : {}) }),
    })
    verifyResponse(response, config)
    const data = await response.json() as { scope?: string; evidence?: Array<Record<string, any>>; sources?: Array<Record<string, any>>; warnings?: unknown[] }
    if (documentId) data.evidence = data.sources
    if (data.scope !== config.scope || !Array.isArray(data.evidence)) throw new Error('Knowledge response scope or evidence is invalid')
    if (config.documents) {
      data.evidence = data.evidence.filter(item => config.documents!.some(doc => doc.document_id === item.document_id))
      for (const item of data.evidence) {
        const version = config.documents.find(doc => doc.document_id === item.document_id)!
        if (item.content_sha256 && item.content_sha256 !== version.content_sha256) throw new Error('Knowledge version changed')
        const live = await fetch(config.base_url + `/api/v1/documents/${encodeURIComponent(item.document_id)}`, {headers: config.headers, signal})
        verifyResponse(live, config)
        const detail = await live.json() as any
        const document = detail.document || detail
        if (document.sha256 !== version.content_sha256 || document.state !== 'ready' || document.retrievable !== true) throw new Error('Knowledge version unavailable or changed')
        item.content_sha256 = version.content_sha256
      }
    }
    // Validate the entire response before exposing even one passage to the model.
    const passages = data.evidence.slice(0, topK).map(item => {
      // /query wraps the engine chunk in metadata; pgvector's document metadata
      // (including its real classification) is one level further inside.
      const rawMetadata = item.metadata || {}
      const metadata = { ...rawMetadata, ...(rawMetadata.metadata || {}) }
      const scope = metadata.scope || (config.scope !== 'all' ? config.scope : undefined)
      if (!['law', 'business_rules', 'project_design'].includes(scope) || (config.scope !== 'all' && scope !== config.scope)) throw new Error('Knowledge evidence is outside the authorized scope')
      if (typeof item.content !== 'string' || !item.content.trim() || typeof item.document_id !== 'string' || !item.document_id) throw new Error('Knowledge evidence has no original document')
      if (documentId && item.document_id !== documentId) throw new Error('Knowledge evidence is outside selected document')
      if (expectedSha && item.content_sha256 !== expectedSha) throw new Error('Knowledge document version has changed')
      return { id: String(item.chunk_id || metadata.chunk_id || metadata.id || item.document_id),
        text: item.content.slice(0, 4000), source: String(item.document_name || '知识库').slice(0, 500),
        document_id: item.document_id, chunk_id: item.chunk_id || metadata.chunk_id || metadata.id || null,
        page: Number.isInteger(item.page) && item.page > 0 ? item.page : null, scope,
        library: config.library, owner_id: config.owner_id ?? null, content_sha256: item.content_sha256 || metadata.content_sha256 }
    })
    const returned: KnowledgeEvidence[] = []
    if (passages.length && config.library === 'personal') state.personalAccessed = true
    for (const item of passages) {
      let existing = state.evidence.find(e => e.library === item.library && e.document_id === item.document_id && e.id === item.id && e.text === item.text)
      if (!existing && state.evidence.length + (state.referenceOffset || 0) < 20) {
        existing = { ...item, reference_id: `E${(state.referenceOffset || 0) + state.evidence.length + 1}` }
        state.evidence.push(existing)
      }
      if (existing) returned.push(existing)
    }
    return { content: JSON.stringify({ query, evidence: returned,
      warnings: (data.warnings || []).length ? ['检索服务提示资料覆盖或解析质量存在限制，请核实原文。'] : [],
      note: returned.length ? '引用这些原文时使用 reference_id；不足时说明缺口。' : '本轮未查到原文（知识库），不能据此认定不存在规定；如需其他来源，遵循本轮工具权限。' }),
      metadata: { result_count: returned.length } }
  } catch {
    state.failed = true
    // Credentials, endpoint and upstream errors must not enter model output/logs.
    throw new Error('本轮知识库检索未完成，未取得可引用依据；请稍后重试。')
  }
}
