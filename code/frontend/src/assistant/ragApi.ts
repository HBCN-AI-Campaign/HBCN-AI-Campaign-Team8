import { useAuthStore } from '@/stores/auth'
import { appPath } from '@/deployment'

export type RagScope = 'business_rules' | 'project_design' | 'law'
export const ragScopeOptions: Array<{value:RagScope;label:string}> = [
  {value:'business_rules',label:'业务规则'},{value:'law',label:'法规与政策'},{value:'project_design',label:'项目方案'},
]
export type RagDocument = {
  id:string; name?:string; filename?:string; scope?:RagScope; sha256?:string;
  state?:string; stage?:string|number; ingestion_status?:string; error?:string|null;
  created_at?:string; updated_at?:string; chunk_count?:number; page_count?:number|null;
  section_count?:number; retrievable?:boolean; retrieval_enabled?:boolean; source_available?:boolean;
  quality?:{status?:string;review_status?:string}|null;
  events?:Array<{at:string;label:string;stage:string}>; [key:string]:unknown;
}
export type PublicRagSubmission = {
  submission_id:string; document_id:string; personal_document_id:string; shared_document_id?:string|null;
  content_sha256:string; title:string; scope:RagScope; status:'pending'|'publishing'|'published'|'rejected';
  rejection_reason?:string; applicant_id?:number; reviewer_name?:string|null; source_url:string; reader_url:string;
  events?:Array<{action:string;at:string;reason?:string}>;
}
export type PublicRagDocument = {document_id:string;content_sha256:string;title:string;status:string;source_kind?:string;origin?:string;retrievable?:boolean;state?:string}
export type RagTextPage = {page?:number;section?:string;text?:string}
export type RagContent = {document?:RagDocument;pages?:RagTextPage[];focus?:{text?:string;chunk_id?:string;page?:number|null}}
export type RagSource = {citation?:number;document_id?:string;document_name?:string;chunk_id?:string;page?:number|null;content?:string;source_url?:string;reader_url?:string;[key:string]:unknown}
export type RagRetrieval = {sources:RagSource[];evidence_status?:string;warnings?:string[]}
export type RagAnswer = RagRetrieval & {query:string;answer:string}

export class RagRequestError extends Error {
  constructor(message:string,readonly status?:number){super(message);this.name='RagRequestError'}
}

const base='/api/assistant/v1/rag'
function headers(json=false):HeadersInit {
  const token=useAuthStore.getState().token
  return {...(json?{'Content-Type':'application/json'}:{}),...(token?{Authorization:'Bearer '+token}:{})}
}
// Only backend-authenticated locators may receive the current user's token.
export function isRagLocator(path?:string):path is string {
  return typeof path==='string'&&/^\/api\/assistant\/v1\/rag\/(?:library\/)?documents\/[a-zA-Z0-9_-]+\/(?:source|content)(?:\?chunk_id=[a-zA-Z0-9_-]+)?$/.test(path)
    || typeof path==='string'&&/^\/api\/assistant\/v1\/rag\/public-submissions\/[a-zA-Z0-9_-]+\/(?:source|content)$/.test(path)
}
function locator(path:string):string {
  if(!isRagLocator(path)) throw new Error('知识库来源地址无效')
  return appPath(path)
}
async function response(path:string,init?:RequestInit){
  const token=useAuthStore.getState().token
  const result=await fetch(path,init)
  if(!result.ok){
    if(result.status===401&&useAuthStore.getState().token===token)useAuthStore.getState().logout()
    const body=await result.json().catch(()=>({})) as {detail?:unknown}
    const detail=body.detail
    const reason=typeof detail==='string'?detail:detail&&typeof detail==='object'&&'message' in detail&&typeof detail.message==='string'?detail.message:null
    throw new RagRequestError(reason||'知识库请求失败（'+result.status+'）',result.status)
  }
  return result
}
function textPages(value:unknown):RagTextPage[]|undefined {
 if(!Array.isArray(value))return undefined
 return value.filter((item):item is Record<string,unknown>=>item!==null&&typeof item==='object'&&!Array.isArray(item)).map(item=>({page:typeof item.page==='number'&&Number.isInteger(item.page)&&item.page>0?item.page:undefined,text:typeof item.text==='string'?item.text:undefined,...(typeof item.section==='string'?{section:item.section}:{})}))
}
async function contentRequest(path:string,signal?:AbortSignal):Promise<RagContent>{
 const result=await (await response(locator(path),{headers:headers(),signal})).json() as RagContent
 return {...result,pages:textPages(result.pages)}
}
async function request<T>(path:string,init?:RequestInit):Promise<T>{return (await response(appPath(path),init)).json() as Promise<T>}
function documentValue(value:unknown):RagDocument {
  if(!value||typeof value!=='object'||Array.isArray(value)||!('id' in value)||typeof value.id!=='string'||!value.id.trim())throw new Error('知识库返回的文件标识无效，无法确认处理状态')
  return value as RagDocument
}
async function receipt(path:string,init:RequestInit):Promise<{document:RagDocument;created?:boolean;status_url?:string}>{
  const result=await request<{document?:unknown;created?:boolean;status_url?:string}>(path,init)
  return {...result,document:documentValue(result?.document)}
}
export const ragApi={
  restoreDocument:(doc:RagDocument)=>receipt(base+'/documents/'+encodeURIComponent(doc.id)+'/restore',{method:'POST',headers:headers(true),body:JSON.stringify({expected_sha256:doc.sha256})}),
  deleteDocument:(doc:RagDocument)=>receipt(base+'/documents/'+encodeURIComponent(doc.id),{method:'DELETE',headers:headers(true),body:JSON.stringify({expected_sha256:doc.sha256})}),
  deleteSharedDocument:(doc:PublicRagDocument)=>receipt(base+'/library/documents/'+encodeURIComponent(doc.document_id),{method:'DELETE',headers:headers(true),body:JSON.stringify({expected_sha256:doc.content_sha256})}),
  async documents(signal?:AbortSignal):Promise<RagDocument[]>{
    const result=await request<{documents?:RagDocument[]}>(base+'/documents',{headers:headers(),signal})
    if(!result||!Array.isArray(result.documents))throw new Error('知识库返回的文档列表格式无效，无法确认是否存在文档')
    const documents=result.documents.map(documentValue)
    if(new Set(documents.map(doc=>doc.id)).size!==documents.length)throw new Error('知识库返回了重复的文件标识，请重新同步列表')
    return documents
  },
  async publicDocuments(signal?:AbortSignal):Promise<PublicRagDocument[]>{
    const result=await request<{documents?:PublicRagDocument[]}>(base+'/library/documents',{headers:headers(),signal})
    if(!result||!Array.isArray(result.documents))throw new Error('公共资料目录格式无效')
    return result.documents
  },
  async myPublicSubmissions():Promise<PublicRagSubmission[]>{
    const result=await request<{submissions?:PublicRagSubmission[]}>(base+'/public-submissions/mine',{headers:headers()})
    return Array.isArray(result?.submissions)?result.submissions:[]
  },
  async publicSubmissions(status:'pending'|'publishing'='pending'):Promise<PublicRagSubmission[]>{
    const result=await request<{submissions?:PublicRagSubmission[]}>(base+'/public-submissions?status='+status,{headers:headers()})
    return Array.isArray(result?.submissions)?result.submissions:[]
  },
  submitPublic:(id:string)=>request<PublicRagSubmission>(base+'/documents/'+encodeURIComponent(id)+'/public-submission',{method:'POST',headers:headers()}),
  approvePublic:(id:string)=>request<PublicRagSubmission>(base+'/public-submissions/'+encodeURIComponent(id)+'/approve',{method:'POST',headers:headers()}),
  rejectPublic:(id:string,reason:string)=>request<PublicRagSubmission>(base+'/public-submissions/'+encodeURIComponent(id)+'/reject',{method:'POST',headers:headers(true),body:JSON.stringify({reason})}),
  upload(file:File,scope:RagScope='business_rules'){
    const body=new FormData();body.append('file',file);body.append('scope',scope)
    return receipt(base+'/documents',{method:'POST',headers:headers(),body})
  },
  document:(id:string)=>request<RagDocument>(base+'/documents/'+encodeURIComponent(id),{headers:headers()}),
  async quality(id:string){const result=await request<RagContent>(base+'/documents/'+encodeURIComponent(id)+'/quality',{headers:headers()});return {...result,pages:textPages(result.pages)}},
  content:(id:string)=>contentRequest(base+'/documents/'+encodeURIComponent(id)+'/content'),
  async source(id:string):Promise<Blob>{return (await response(appPath(base+'/documents/'+encodeURIComponent(id)+'/source'),{headers:headers()})).blob()},
  readLocator:(path:string,signal?:AbortSignal)=>contentRequest(path,signal),
  async sourceLocator(path:string,signal?:AbortSignal):Promise<Blob>{return (await response(locator(path),{headers:headers(),signal})).blob()},
  retry:(id:string)=>receipt(base+'/documents/'+encodeURIComponent(id)+'/retry',{method:'POST',headers:headers()}),
  retrievalEnabled:(doc:RagDocument,enabled:boolean)=>receipt(base+'/documents/'+encodeURIComponent(doc.id)+'/retrieval',{method:'PUT',headers:headers(true),body:JSON.stringify({enabled,expected_sha256:doc.sha256})}),
  retrieval:(query:string,scope:RagScope='business_rules')=>request<RagRetrieval>(base+'/retrievals',{method:'POST',headers:headers(true),body:JSON.stringify({query,scope,top_k:6})}),
}
