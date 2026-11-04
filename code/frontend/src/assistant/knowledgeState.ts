import type { RagDocument } from './ragApi'

export const documentName = (doc:RagDocument) => doc.name || doc.filename || doc.id
export const processingDocument = (doc:RagDocument) => doc.state === 'queued' || doc.state === 'processing'
export const searchableDocument = (doc:RagDocument) => doc.retrievable === true
export const needsQualityCheck = (doc:RagDocument) => doc.ingestion_status === 'ready_with_quality_warning' || doc.stage === 'ready_with_warnings' || ['pending','recheck_required'].includes(doc.quality?.review_status || '')

const stages:Record<string,string> = {
  received:'文件已接收，等待处理', parsing:'正在解析原文', splitting:'正在切分片段',
  embedding:'正在生成向量', indexing:'正在建立检索索引', ready:'索引已完成',
  ready_with_warnings:'索引已完成，部分内容待原文核对',
}
export function documentStatus(doc:RagDocument):{label:string;color:string} {
  if(searchableDocument(doc))return {label:'可检索',color:'green'}
  if(doc.state === 'ready' && doc.retrieval_enabled === false)return {label:'已停用',color:'default'}
  if(doc.state === 'ready')return {label:doc.retrievable===false?'索引已完成 · 不可检索':'索引已完成 · 检索状态待确认',color:'orange'}
  if(doc.state === 'failed')return {label:'入库失败',color:'red'}
  if(doc.state === 'quality_review' || doc.state === 'quality_rejected')return {label:'解析需核对',color:'orange'}
  if(doc.state === 'withdrawn')return {label:'已撤回',color:'default'}
  if(doc.state === 'quarantined')return {label:'资料已隔离',color:'orange'}
  if(doc.state === 'queued')return {label:'等待处理',color:'blue'}
  if(doc.state === 'processing')return {label:stages[String(doc.stage)] || '处理中',color:'blue'}
  return {label:'状态待确认',color:'default'}
}
export function documentGuidance(doc:RagDocument):string {
  if(searchableDocument(doc))return '服务已确认该文件可用于知识库检索。'
  if(processingDocument(doc))return '文件已接收，后台继续处理；当前尚不可检索。可收起面板，重新打开时同步服务器状态。'
  if(doc.state === 'failed')return '请核对下方服务错误原因。问题排除后可重试同一文件，无需重复上传。'
  if(doc.state === 'ready')return doc.retrieval_enabled === false ? '该文件已停止参与检索，可按需重新启用。' : '服务尚未确认该文件可检索，请刷新状态并核对索引结果。'
  if(doc.state === 'quality_review' || doc.state === 'quality_rejected')return '服务未提供可安全检索的内容；可查看原文及解析结果，核对文件后重新提供材料。'
  if(doc.state === 'quarantined')return '服务已隔离该资料，当前不可检索；请核对原件及服务记录的原因。'
  if(doc.state === 'withdrawn')return '该资料已撤回，不参与知识库检索。'
  return '服务返回的状态尚不能确认处理结果，请刷新状态；不要将上传接收视为入库完成。'
}
export function eventTime(value:string):string {
  const date=new Date(value)
  return Number.isNaN(date.getTime()) ? '时间未返回' : date.toLocaleString()
}
