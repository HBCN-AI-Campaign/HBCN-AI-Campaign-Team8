import {searchKnowledge, verifyResponse, type KnowledgeConfig, type KnowledgeState} from './knowledge-mode'
import {recordRagPassages, type ExternalReceipts} from './business-evidence'

export type RagInput = {action?: 'directory' | 'read' | 'search'; query?: string;
  library?: 'personal' | 'shared'; document_id?: string; start?: number; limit?: number; top_k?: number}
const uuid = /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i

async function get(config: KnowledgeConfig, path: string) {
  if (config.unavailable) throw new Error('公共目录暂不可用')
  const signal = AbortSignal.timeout(30_000)
  if (config.library === 'personal') {
    const response = await fetch(config.base_url + '/api/v1/namespace', {headers: config.headers, signal})
    verifyResponse(response, config)
    if ((await response.json() as any).contract !== 'personal-pg-v1') throw new Error('Personal namespace unavailable')
  }
  const response = await fetch(config.base_url + path, {headers: config.headers, signal})
  verifyResponse(response, config)
  return await response.json() as any
}

export async function ragDocumentTool(config: KnowledgeConfig, state: KnowledgeState, input: RagInput) {
  const connections = [config, ...(config.shared ? [config.shared] : [])]
    .filter(c => !input.library || c.library === input.library)
  if (!connections.length) throw new Error('本轮无权访问所选知识库')
  const action = input.action || 'search'
  const start = Math.max(0, Math.floor(input.start || 0))
  const limit = Math.min(50, Math.max(1, Math.floor(input.limit || 20)))
  if (action === 'directory') {
    const documents: any[] = [], warnings: string[] = []
    for (const c of connections) {
      try {
        const data = await get(c, '/api/v1/documents')
        state.directoryRead = true
        for (const doc of data.documents || []) {
          if (c.documents && !c.documents.some(v => v.document_id === doc.id && v.content_sha256 === doc.sha256)) continue
          if (doc.state === 'withdrawn' || (c.scope !== 'all' && doc.scope !== c.scope)) continue
          const query = String(input.query || '').toLocaleLowerCase()
          if (query && ![doc.id, doc.name].some(v => String(v || '').toLocaleLowerCase().includes(query))) continue
          documents.push({document_id: doc.id, title: doc.name, content_sha256: doc.sha256,
            scope: doc.scope, library: c.library, state: doc.state, retrievable: doc.retrievable,
            chunk_count: doc.chunk_count, source_kind: c.library === 'shared' ? 'shared' : 'personal'})
        }
        if (c.library === 'personal' && documents.some(doc => doc.library === 'personal')) state.personalAccessed = true
      } catch { warnings.push(`${c.library === 'personal' ? '个人' : '公共'}知识库目录本轮未取得，不能据此认定文件不存在。`) }
    }
    return {content: JSON.stringify({documents: documents.slice(start, start + limit), total: documents.length,
      next_start: start + limit < documents.length ? start + limit : null, warnings,
      note: '目录是文件身份和状态，不是正文证据；使用library及document_id读取原文或限定检索。'}), metadata: {result_count: 0}}
  }
  if (!input.document_id && action === 'search') return searchKnowledge(connections[0], state, String(input.query || ''), input.top_k || 4)
  if (!input.document_id || !uuid.test(input.document_id)) throw new Error('先从目录选择真实文档UUID')
  if (connections.length !== 1) throw new Error('请选择目录中该文档的library')
  const selected = connections[0]
  const authorized = selected.documents?.find(doc => doc.document_id === input.document_id)
  if (selected.documents && !authorized) throw new Error('文档不在本轮公共目录授权范围')
  const detail = await get(selected, `/api/v1/documents/${input.document_id}`)
  const doc = detail.document || detail
  if (doc.id !== input.document_id || doc.state === 'withdrawn'
    || (selected.scope !== 'all' && doc.scope !== selected.scope)) throw new Error('文档不在本轮授权范围')
  if (authorized && authorized.content_sha256 !== doc.sha256) throw new Error('公共资料版本已变化')
  if (selected.library === 'personal') state.personalAccessed = true
  if (action === 'search') {
    // The existing RAG filtered retrieval performs semantic search within the UUID.
    return searchKnowledge({...selected, scope: doc.scope}, state, String(input.query || ''), input.top_k || 4, input.document_id, doc.sha256)
  }
  const data = await get(selected, `/api/v1/documents/${input.document_id}/content`)
  if (data.document?.sha256 !== doc.sha256) throw new Error('资料版本已变化，请重新读取目录')
  const sections: any[] = []
  for (const [index, page] of (data.pages || []).entries()) {
    const text = String(page.text || '')
    for (let offset = 0; offset < text.length; offset += 4000) sections.push({index, offset, text: text.slice(offset, offset + 4000), page: page.page})
  }
  const evidence = sections.slice(start, start + Math.min(limit, 8)).map(section => {
    const id = `${doc.id}:${section.index}:${section.offset}:${doc.sha256}`
    let item = state.evidence.find(e => e.id === id && e.library === selected.library)
    if (!item && state.evidence.length + (state.referenceOffset || 0) < 20) {
      item = {id, reference_id: `E${(state.referenceOffset || 0) + state.evidence.length + 1}`,
        text: section.text, source: doc.name, document_id: doc.id, chunk_id: null,
        page: Number.isInteger(section.page) && section.page > 0 ? section.page : null,
        scope: doc.scope, library: selected.library, content_sha256: doc.sha256}
      item.owner_id = selected.owner_id ?? null
      state.evidence.push(item)
    }
    return item
  }).filter(Boolean)
  state.searches++
  const next = start + Math.min(limit, 8)
  return {content: JSON.stringify({document_id: doc.id, content_sha256: doc.sha256, evidence,
    total_sections: sections.length, next_start: next < sections.length ? next : null,
    note: '仅本次返回的原文可用reference_id引用；未读完不得声称已读全文。'}), metadata: {result_count: evidence.length}}
}

/** Reuse the same reader, but register business EXT receipts instead of chat E references. */
export async function businessKnowledgeTool(config: KnowledgeConfig, input: RagInput, receipts: ExternalReceipts | undefined, callID: string) {
  const configs = [config, ...(config.shared ? [config.shared] : [])].filter(c => !input.library || c.library === input.library)
  if (!configs.length) throw new Error('本次审核无权访问所选库')
  const evidence: any[] = [], warnings: string[] = [...(config.warnings || [])], directories: any[] = []
  const action = input.action || 'search'
  for (const c of configs) {
    const state: KnowledgeState = {evidence: [], failed: false, searches: 0}
    try {
      const result = await ragDocumentTool({...c, shared: undefined}, state, {...input, library: c.library})
      const data = JSON.parse(result.content)
      directories.push(...(data.documents || []))
      evidence.push(...(data.evidence || []))
      warnings.push(...(data.warnings || []))
      if (data.next_start != null) warnings.push(`${c.library}资料未读完，next_start=${data.next_start}；请按相同library和UUID继续读取。`)
    } catch { warnings.push(`${c.library === 'personal' ? '本人个人' : '公共'}资料本轮未取得；不代表资料不存在，其他授权库继续。`) }
  }
  const passages = recordRagPassages(receipts, evidence.map(item => ({content: item.text, document_id: item.document_id,
    document_name: item.source, page: item.page, library: item.library, owner_id: item.owner_id,
    content_sha256: item.content_sha256, metadata: {scope: item.scope, chunk_id: item.chunk_id,
      source_url: `/api/assistant/v1/rag/${item.library === 'shared' ? 'library/' : ''}documents/${item.document_id}/source`,
      reader_url: `/api/assistant/v1/rag/${item.library === 'shared' ? 'library/' : ''}documents/${item.document_id}/content`
        + (item.chunk_id ? `?chunk_id=${item.chunk_id}` : '')}})), evidence.length, callID)
  return {content: JSON.stringify({action, documents: directories, passages, warnings,
    citation_note: '正文引文只使用本轮external_source_ref、真实page及逐字excerpt；目录不是正文或全名单核验。'}), metadata: {passage_count: passages.length}}
}
