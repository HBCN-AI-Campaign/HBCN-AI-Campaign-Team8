import { act, cleanup, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '@/stores/auth'
import { ragApi, type RagDocument } from '@/assistant/ragApi'
import { KNOWLEDGE_POLL_MS, useKnowledgeDocuments } from '@/assistant/useKnowledgeDocuments'

vi.mock('@/assistant/ragApi',async original=>({...await original<typeof import('@/assistant/ragApi')>(),ragApi:{documents:vi.fn(),upload:vi.fn(),retry:vi.fn(),restoreDocument:vi.fn()}}))
const queued:RagDocument={id:'fixture-1',name:'隔离测试.txt',scope:'business_rules',state:'queued',stage:'received',retrievable:false,sha256:'ab'.repeat(32)}
const ready:RagDocument={...queued,state:'ready',stage:'ready',retrievable:true,retrieval_enabled:true,chunk_count:2}
const file={name:'隔离测试.txt',arrayBuffer:async()=>new Uint8Array([1]).buffer} as File
function deferred<T>(){let resolve!:(value:T)=>void;let reject!:(error:Error)=>void;const promise=new Promise<T>((yes,no)=>{resolve=yes;reject=no});return{promise,resolve,reject}}
async function settle(){await act(async()=>{})}
async function tick(ms=KNOWLEDGE_POLL_MS){await act(async()=>{await vi.advanceTimersByTimeAsync(ms)})}
beforeEach(()=>{
  vi.resetAllMocks();vi.useFakeTimers()
  vi.spyOn(document,'visibilityState','get').mockReturnValue('visible')
  vi.stubGlobal('crypto',{subtle:{digest:vi.fn().mockResolvedValue(new Uint8Array(32).fill(0xab).buffer)}})
  useAuthStore.getState().setAuth('isolated-test-token','reviewer','隔离测试')
  vi.mocked(ragApi.documents).mockResolvedValue([])
})
afterEach(()=>{cleanup();vi.useRealTimers();vi.unstubAllGlobals();vi.restoreAllMocks()})

describe('knowledge ingestion lifecycle (mocked HTTP; no real upload or AI)',()=>{
  it('keeps a deleted duplicate unavailable until the user explicitly re-adds it',async()=>{
    const deleted={...queued,state:'withdrawn',retrievable:false,sha256:'a'.repeat(64)}
    const ready={...deleted,state:'ready',retrievable:true}
    vi.mocked(ragApi.documents).mockResolvedValue([])
    vi.mocked(ragApi.upload).mockResolvedValue({document:deleted,created:false})
    vi.mocked(ragApi.restoreDocument).mockResolvedValue({document:ready})
    const {result}=renderHook(()=>useKnowledgeDocuments(true))
    await settle()
    await act(async()=>{await result.current.upload(new File(['test'],'again.txt'),'business_rules')})
    expect(result.current.uploadNotice?.kind).toBe('withdrawn')
    expect(result.current.docs).toEqual([])
    expect(ragApi.restoreDocument).not.toHaveBeenCalled()
    vi.mocked(ragApi.documents).mockResolvedValue([ready])
    await act(async()=>{await result.current.mutate(()=>ragApi.restoreDocument(deleted))})
    expect(result.current.uploadNotice?.kind).toBe('accepted')
    expect(result.current.docs[0].state).toBe('ready')
    expect(ragApi.upload).toHaveBeenCalledTimes(1)
  })
  it('keeps unknown counts while loading, refreshes actual states sequentially and stops at ready',async()=>{
    const first=deferred<RagDocument[]>(),second=deferred<RagDocument[]>()
    vi.mocked(ragApi.documents).mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise).mockResolvedValue([ready])
    const {result}=renderHook(()=>useKnowledgeDocuments(true))
    expect(result.current.loaded).toBe(false)
    await act(async()=>first.resolve([queued]))
    await tick()
    expect(ragApi.documents).toHaveBeenCalledTimes(2)
    await tick(12000)
    expect(ragApi.documents).toHaveBeenCalledTimes(2)
    await act(async()=>second.resolve([{...queued,state:'processing',stage:'indexing'}]))
    expect(result.current.docs[0].stage).toBe('indexing')
    await tick()
    expect(result.current.docs).toEqual([ready])
    expect(result.current.pending).toBe(false)
    await tick(20000)
    expect(ragApi.documents).toHaveBeenCalledTimes(3)
  })
  it('keeps stale results explicit on read failure and resumes only after successful reload',async()=>{
    vi.mocked(ragApi.documents).mockResolvedValueOnce([queued]).mockRejectedValueOnce(new Error('状态读取失败（503）')).mockResolvedValue([ready])
    const {result}=renderHook(()=>useKnowledgeDocuments(true));await settle();await tick()
    expect(result.current.docs).toEqual([queued]);expect(result.current.loaded).toBe(true)
    expect(result.current.loadError).toContain('503');expect(result.current.lastSynced).not.toBeNull()
    await tick(20000);expect(ragApi.documents).toHaveBeenCalledTimes(2)
    await act(async()=>{await result.current.refresh()})
    expect(result.current.loadError).toBe('');expect(result.current.docs).toEqual([ready])
  })
  it('aborts closed reads and ignores their late results after reopening',async()=>{
    const old=deferred<RagDocument[]>()
    vi.mocked(ragApi.documents).mockReturnValueOnce(old.promise).mockResolvedValue([ready])
    const {result,rerender}=renderHook(({open})=>useKnowledgeDocuments(open),{initialProps:{open:true}})
    const signal=vi.mocked(ragApi.documents).mock.calls[0][0]
    rerender({open:false});expect(signal?.aborted).toBe(true)
    rerender({open:true});await settle()
    await act(async()=>old.resolve([queued]))
    expect(result.current.docs).toEqual([ready])
  })
  it('retains an upload receipt arriving while closed and restores server states after reopening/remount',async()=>{
    const accepted=deferred<{document:RagDocument;created:boolean}>()
    vi.mocked(ragApi.upload).mockReturnValue(accepted.promise)
    const {result,rerender,unmount}=renderHook(({open})=>useKnowledgeDocuments(open),{initialProps:{open:true}})
    await settle()
    let upload!:Promise<void>
    await act(async()=>{upload=result.current.upload(file,'business_rules')})
    rerender({open:false})
    await act(async()=>{accepted.resolve({document:queued,created:true});await upload})
    expect(result.current.uploadNotice?.kind).toBe('accepted');expect(result.current.selected).toBe(queued.id)
    expect(ragApi.documents).toHaveBeenCalledTimes(1)
    vi.mocked(ragApi.documents).mockResolvedValue([ready]);rerender({open:true});await settle()
    expect(result.current.docs).toEqual([ready]);expect(result.current.selected).toBe(queued.id)
    unmount()
    const reopened=renderHook(()=>useKnowledgeDocuments(true));await settle()
    expect(reopened.result.current.docs).toEqual([ready]);expect(reopened.result.current.pending).toBe(false)
  })
  it('uses created=false without duplicating a row or resubmitting ingestion',async()=>{
    vi.mocked(ragApi.documents).mockResolvedValue([ready])
    vi.mocked(ragApi.upload).mockResolvedValue({document:ready,created:false})
    const {result}=renderHook(()=>useKnowledgeDocuments(true));await settle()
    await act(async()=>{await result.current.upload(file,'business_rules')})
    expect(result.current.uploadNotice?.kind).toBe('duplicate');expect(result.current.docs).toHaveLength(1)
    await tick(20000);expect(ragApi.upload).toHaveBeenCalledTimes(1)
  })
  it('reconciles unknown upload outcomes only by scope and hash, without automatic re-upload',async()=>{
    vi.mocked(ragApi.documents).mockResolvedValue([{...ready,scope:'law'}])
    vi.mocked(ragApi.upload).mockRejectedValue(new TypeError('Failed to fetch'))
    const {result}=renderHook(()=>useKnowledgeDocuments(true));await settle()
    await act(async()=>{await result.current.upload(file,'business_rules')})
    expect(result.current.uploadNotice?.kind).toBe('unknown')
    vi.mocked(ragApi.documents).mockResolvedValue([ready])
    await act(async()=>{await result.current.refresh()})
    expect(result.current.uploadNotice?.kind).toBe('accepted');expect(result.current.selected).toBe(ready.id)
    expect(ragApi.upload).toHaveBeenCalledTimes(1)
  })
  it('retries one failed document once and retains the same id for subsequent polling',async()=>{
    vi.mocked(ragApi.documents).mockResolvedValueOnce([{...queued,state:'failed',error:'解析失败'}]).mockResolvedValue([queued])
    const retry=deferred<{document:RagDocument}>()
    vi.mocked(ragApi.retry).mockReturnValue(retry.promise)
    const {result}=renderHook(()=>useKnowledgeDocuments(true));await settle()
    let mutation!:Promise<void>
    await act(async()=>{mutation=result.current.mutate(()=>ragApi.retry(queued.id));void result.current.mutate(()=>ragApi.retry(queued.id))})
    expect(ragApi.retry).toHaveBeenCalledTimes(1)
    await act(async()=>{retry.resolve({document:queued});await mutation})
    expect(result.current.docs[0].id).toBe(queued.id);expect(result.current.pending).toBe(true)
    vi.mocked(ragApi.documents).mockResolvedValue([ready]);await tick()
    expect(result.current.docs[0].retrievable).toBe(true)
  })
  it('keeps a slow read pending without inventing a timeout or duplicating requests',async()=>{
    vi.mocked(ragApi.documents).mockImplementation(signal=>new Promise((_,reject)=>signal?.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError')))))
    const {result,unmount}=renderHook(()=>useKnowledgeDocuments(true))
    const signal=vi.mocked(ragApi.documents).mock.calls[0][0]
    await tick(30000)
    expect(result.current.loading).toBe(true);expect(result.current.loaded).toBe(false)
    expect(result.current.loadError).toBe('');expect(result.current.docs).toEqual([])
    expect(signal?.aborted).toBe(false)
    await tick(40000);expect(ragApi.documents).toHaveBeenCalledTimes(1)
    unmount();expect(signal?.aborted).toBe(true)
  })
  it('stops automatically for quality-review terminal results',async()=>{
    vi.mocked(ragApi.documents).mockResolvedValue([{...queued,state:'quality_review',stage:'quality_review'}])
    const {result}=renderHook(()=>useKnowledgeDocuments(true));await settle();await tick(20000)
    expect(result.current.pending).toBe(false);expect(ragApi.documents).toHaveBeenCalledTimes(1)
  })
})
