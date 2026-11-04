import { describe, expect, it } from 'vitest'
import { documentGuidance, documentStatus, processingDocument, searchableDocument, needsQualityCheck, eventTime } from '@/assistant/knowledgeState'

describe('knowledge ingestion DTO presentation (isolated fixtures)',()=>{
  it.each(['received','parsing','splitting','embedding','indexing'])('does not promote stage %s to a new state or retrieval success',stage=>{
    const doc={id:'fixture',state:'processing',stage,retrievable:false}
    expect(processingDocument(doc)).toBe(true)
    expect(searchableDocument(doc)).toBe(false)
    expect(documentStatus(doc).color).toBe('blue')
    expect(documentGuidance(doc)).toContain('尚不可检索')
  })
  it.each(['ready','failed','quality_review','quality_rejected','quarantined','withdrawn'])('stops polling terminal state %s even if its stage is old',state=>{
    expect(processingDocument({id:'fixture',state,stage:'embedding'})).toBe(false)
  })
  it('requires the explicit service retrieval flag and retains quality warnings',()=>{
    const ready={id:'fixture',state:'ready',stage:'ready_with_warnings',retrieval_enabled:true,chunk_count:2}
    expect(searchableDocument(ready)).toBe(false)
    expect(documentStatus(ready).label).toContain('待确认')
    expect(documentStatus({...ready,retrievable:false}).label).toContain('不可检索')
    expect(documentStatus({...ready,retrievable:true}).label).toBe('可检索')
    expect(needsQualityCheck(ready)).toBe(true)
  })
  it('does not invent a progress state or timestamp for unknown responses',()=>{
    expect(documentStatus({id:'fixture',state:'new_server_state',stage:5}).label).toBe('状态待确认')
    expect(processingDocument({id:'fixture',state:'new_server_state'})).toBe(false)
    expect(eventTime('invalid')).toBe('时间未返回')
  })
})
