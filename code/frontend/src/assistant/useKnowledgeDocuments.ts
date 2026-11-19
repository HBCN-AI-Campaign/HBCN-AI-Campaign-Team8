import { useCallback, useEffect, useRef, useState } from 'react'
import { useAuthStore } from '@/stores/auth'
import { ragApi, RagRequestError, type PublicRagDocument, type RagDocument, type RagScope } from './ragApi'
import { processingDocument } from './knowledgeState'

export const KNOWLEDGE_POLL_MS=4000
type UploadNotice={kind:'uploading'|'accepted'|'duplicate'|'withdrawn'|'unknown'|'rejected';name:string;scope:RagScope;sha256?:string;id?:string;reason?:string}
const failure=(cause:unknown)=>cause instanceof Error?cause.message:'知识库请求失败'

/** The shared endpoint returns the entire authorized catalogue, without pagination. */
export function usePublicKnowledgeDocuments(open:boolean){
  const token=useAuthStore(state=>state.token)
  const [docs,setDocs]=useState<PublicRagDocument[]>([])
  const [loaded,setLoaded]=useState(false),[loading,setLoading]=useState(false),[error,setError]=useState('')
  const [lastSynced,setLastSynced]=useState<string|null>(null)
  const active=useRef(false),request=useRef(0),read=useRef<AbortController|null>(null)
  const refresh=useCallback(async()=>{
    if(!active.current||read.current)return
    const attempt=++request.current,controller=new AbortController()
    read.current=controller;setLoading(true);setError('')
    try{
      const rows=await ragApi.publicDocuments(controller.signal)
      if(attempt!==request.current||!active.current)return
      setDocs(rows);setLoaded(true);setLastSynced(new Date().toISOString())
    }catch(cause){if(attempt===request.current&&active.current)setError(failure(cause))}
    finally{if(attempt===request.current){read.current=null;setLoading(false)}}
  },[])
  useEffect(()=>{
    setDocs([]);setLoaded(false);setLastSynced(null);setError('')
  },[token])
  useEffect(()=>{
    active.current=open
    if(open)void refresh()
    else setLoading(false)
    return()=>{active.current=false;request.current++;read.current?.abort();read.current=null}
  },[open,token,refresh])
  const remove=useCallback((id:string)=>setDocs(rows=>rows.filter(row=>row.document_id!==id)),[])
  return {docs,loaded,loading,error,lastSynced,refresh,remove}
}

/** Reads persisted service states; timers only refresh data, never advance ingestion. */
export function useKnowledgeDocuments(open:boolean){
  const token=useAuthStore(state=>state.token)
  const [docs,setDocs]=useState<RagDocument[]>([])
  const [loaded,setLoaded]=useState(false),[loading,setLoading]=useState(false),[loadError,setLoadError]=useState('')
  const [lastSynced,setLastSynced]=useState<string|null>(null),[actionError,setActionError]=useState('')
  const [selected,setSelected]=useState<string|null>(null),[receiptDocument,setReceiptDocument]=useState<RagDocument|null>(null)
  const [uploadNotice,setUploadNotice]=useState<UploadNotice|null>(null),[uploading,setUploading]=useState(false),[busy,setBusy]=useState(false)
  const active=useRef(open),mounted=useRef(false),identity=useRef(token),request=useRef(0)
  const read=useRef<AbortController|null>(null),uploadLock=useRef(false),mutationLock=useRef(false),notice=useRef<UploadNotice|null>(null)
  identity.current=token
  const setNotice=useCallback((value:UploadNotice|null)=>{notice.current=value;setUploadNotice(value)},[])
  const cancelRead=useCallback(()=>{request.current++;read.current?.abort();read.current=null},[])
  const refresh=useCallback(async()=>{
    if(!active.current || read.current)return
    const attempt=++request.current,owner=identity.current,controller=new AbortController()
    read.current=controller;setLoading(true)
    try{
      const result=await ragApi.documents(controller.signal)
      if(!mounted.current || !active.current || owner!==identity.current || attempt!==request.current)return
      setDocs(result);setLoaded(true);setLoadError('');setLastSynced(new Date().toISOString())
      const pending=notice.current
      if(pending?.kind==='unknown' && pending.sha256){
        const found=result.find(doc=>doc.scope===pending.scope && doc.sha256===pending.sha256)
        if(found){setNotice({...pending,kind:'accepted',id:found.id,reason:'已按资料范围与文件摘要在服务器列表中找到记录。'});setReceiptDocument(found);setSelected(found.id)}
      }
      return result
    }catch(cause){
      if(mounted.current && active.current && owner===identity.current && attempt===request.current){
        setLoadError(failure(cause))
      }
    }finally{
      if(attempt===request.current){read.current=null;if(mounted.current)setLoading(false)}
    }
  },[setNotice])
  useEffect(()=>{
    mounted.current=true
    return()=>{mounted.current=false;cancelRead()}
  },[cancelRead])
  useEffect(()=>{
    setDocs([]);setLoaded(false);setLastSynced(null);setLoadError('');setActionError('')
    setSelected(null);setReceiptDocument(null);setNotice(null)
  },[token,setNotice])
  useEffect(()=>{
    active.current=open;cancelRead();setLoading(false)
    if(open)void refresh()
    return()=>{active.current=false;cancelRead()}
  },[open,token,cancelRead,refresh])
  const pending=docs.some(processingDocument) || Boolean(receiptDocument && !docs.some(doc=>doc.id===receiptDocument.id) && processingDocument(receiptDocument))
  useEffect(()=>{
    if(!open || !pending || loading || loadError || busy || document.visibilityState==='hidden')return
    const timer=setTimeout(()=>void refresh(),KNOWLEDGE_POLL_MS)
    return()=>clearTimeout(timer)
  },[open,pending,loading,loadError,busy,docs,refresh])
  useEffect(()=>{
    if(!open)return
    const resume=()=>{if(document.visibilityState!=='hidden')void refresh()}
    document.addEventListener('visibilitychange',resume)
    return()=>document.removeEventListener('visibilitychange',resume)
  },[open,refresh])
  const accept=useCallback((document:RagDocument)=>{
    cancelRead();setLoading(false)
    if(document.state==='withdrawn'){
      setDocs(items=>items.filter(item=>item.id!==document.id))
      setReceiptDocument(null);setSelected(null)
      return
    }
    setDocs(items=>[document,...items.filter(item=>item.id!==document.id)])
    setReceiptDocument(document)
  },[cancelRead])
  async function upload(file:File,scope:RagScope){
    if(uploadLock.current)return
    uploadLock.current=true;setUploading(true);setActionError('')
    const owner=identity.current
    let sha256:string|undefined
    setNotice({kind:'uploading',name:file.name,scope})
    try{
      // Local digest only: reconcile uncertain receipts without re-uploading or matching by filename.
      try{sha256=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await file.arrayBuffer())),byte=>byte.toString(16).padStart(2,'0')).join('')}catch{/* Upload remains available when local digest support is absent. */}
      if(!mounted.current || owner!==identity.current)return
      setNotice({kind:'uploading',name:file.name,scope,sha256})
      const result=await ragApi.upload(file,scope)
      if(!mounted.current || owner!==identity.current)return
      if(result.document.state==='withdrawn'){
        setReceiptDocument(result.document);setSelected(null)
        setNotice({kind:'withdrawn',name:file.name,scope,sha256,id:result.document.id})
        return
      }
      accept(result.document);setSelected(result.document.id)
      setNotice({kind:result.created===false?'duplicate':'accepted',name:file.name,scope,sha256,id:result.document.id})
      if(active.current)await refresh()
    }catch(cause){
      if(!mounted.current || owner!==identity.current)return
      const rejected=cause instanceof RagRequestError && [400,413,415,422].includes(cause.status||0)
      setNotice({kind:rejected?'rejected':'unknown',name:file.name,scope,sha256,reason:failure(cause)})
      if(active.current)await refresh()
    }finally{uploadLock.current=false;if(mounted.current){setUploading(false)}}
  }
  async function mutate(operation:()=>Promise<{document:RagDocument}>){
    if(mutationLock.current)return
    mutationLock.current=true;setBusy(true);setActionError('')
    const owner=identity.current
    try{
      const result=await operation()
      if(!mounted.current || owner!==identity.current)return
      accept(result.document)
      if(notice.current?.kind==='withdrawn'&&notice.current.id===result.document.id&&result.document.state==='ready'){
        setNotice({...notice.current,kind:'accepted',reason:'已重新添加保留的原件和切片，未重复解析。'})
      }
      if(active.current)await refresh()
    }catch(cause){
      if(mounted.current && owner===identity.current){setActionError(failure(cause));if(active.current)await refresh()}
    }finally{mutationLock.current=false;if(mounted.current)setBusy(false)}
  }
  return {docs,loaded,loading,loadError,lastSynced,actionError,selected,setSelected,receiptDocument,uploadNotice,uploading,busy,pending,refresh,upload,mutate}
}
