import {useEffect, useRef, useState} from 'react'
import {Alert, Button, Space, Tag, Upload} from 'antd'
import {DownloadOutlined, PaperClipOutlined} from '@ant-design/icons'
import {appPath} from '@/deployment'
import {useAuthStore} from '@/stores/auth'
import {rowLabels} from '@/parsing/FieldRowsEditor'

export interface ConversationFile {
  id: string; name: string; kind: 'input'|'output'; size: number
  receipt?: {written: {sheet:string;cell:string;value:unknown;source:string}[]; errors: {reason:string}[]; missing: string[]; formula_note: string}
}
const base = (session: number) => `/api/assistant/v1/workspace/sessions/${session}/files`

function sourceText(source: string): string {
  const value = source.trim()
  const field = value.match(/^(task|documents?|results?)\.([\w.[\]-]+)$/)
  if (field) {
    const label = rowLabels[field[2].split('.').at(-1) || '']
    const origin = field[1] === 'task' ? '任务资料' : field[1].startsWith('result') ? '审核结果' : '材料资料'
    return label ? `${origin} · ${label}` : origin
  }
  return /[\u3400-\u9fff]/.test(value) ? value : '业务资料'
}

async function request(path: string, options?: RequestInit) {
  const token = useAuthStore.getState().token
  const response = await fetch(appPath(path), {...options, headers:{Authorization:`Bearer ${token}`}})
  if (!response.ok) {
    if (response.status === 401 && useAuthStore.getState().token === token) useAuthStore.getState().logout()
    const data = await response.json().catch(()=>({})) as {detail?: string}
    throw new Error(data.detail || `附件操作失败 (${response.status})`)
  }
  return response
}

export function ConversationFiles({sessionId, ensureSession, disabled, revision, uploading, onUploading}: {
  sessionId: number|null; ensureSession:()=>Promise<number|null>; disabled: boolean; revision: string
  uploading: boolean; onUploading:(sessionId:number,value:boolean)=>void
}) {
  const [files, setFiles] = useState<ConversationFile[]>([])
  const [error, setError] = useState('')
  const [preparing, setPreparing] = useState<{sessionId:number|null}|null>(null)
  const uploads = useRef(new Set<number|null>())
  const busy = uploading || Boolean(preparing && preparing.sessionId===sessionId)
  const [refresh, setRefresh] = useState(0)
  const current = useRef(sessionId)
  current.current = sessionId
  useEffect(()=>{
    setFiles([]);setError('')
    if (sessionId === null) return
    let active = true
    void request(base(sessionId)).then(response=>response.json()).then((value:ConversationFile[])=>{if(active)setFiles(value)})
      .catch(cause=>{if(active)setError(cause instanceof Error?cause.message:'附件加载失败')})
    return ()=>{active=false}
  },[sessionId,revision,refresh])

  async function upload(file: File) {
    if(disabled || uploading || uploads.current.has(sessionId))return
    const preparation={sessionId}
    let lockedId=sessionId,notified=false
    uploads.current.add(lockedId);setPreparing(preparation);setError('')
    let id = sessionId
    try {
      id ??= await ensureSession()
      if (id === null) throw new Error('创建会话失败，请重试')
      uploads.current.delete(lockedId);lockedId=id;uploads.current.add(id)
      onUploading(id,true);notified=true
      setPreparing(value=>value===preparation?null:value)
      const form = new FormData();form.append('file',file)
      await request(base(id),{method:'POST',body:form})
      if(current.current===id)setRefresh(value=>value+1)
    } catch(cause){if(current.current===id)setError(cause instanceof Error?cause.message:'附件上传失败')}
    finally{
      uploads.current.delete(lockedId)
      setPreparing(value=>value===preparation?null:value)
      if(notified && id!==null)onUploading(id,false)
    }
  }

  async function download(file: ConversationFile) {
    if(sessionId===null)return
    setError('')
    try{
      const response = await request(`${base(sessionId)}/${file.id}`)
      const blob = await response.blob(), url = URL.createObjectURL(blob)
      const link=document.createElement('a');link.href=url;link.download=file.name;link.click()
      setTimeout(()=>URL.revokeObjectURL(url),1000)
    }catch(cause){if(current.current===sessionId)setError(cause instanceof Error?cause.message:'附件下载失败')}
  }

  return <div aria-label="会话附件" style={{paddingBlock:8}}>
    <Space wrap>
      <Upload accept=".xlsx,.csv,.txt,.json,.pdf" showUploadList={false} disabled={disabled||busy}
        beforeUpload={file=>{void upload(file);return false}}>
        <Button icon={<PaperClipOutlined/>} loading={busy} disabled={disabled||busy}>上传附件</Button>
      </Upload>
      <span className="hy-muted">Excel 模板、业务数据或材料 · 每份最多 20 MB</span>
    </Space>
    {files.map(file=><div key={file.id} style={{marginTop:6}}>
      <Tag color={file.kind==='output'?'green':undefined}>{file.kind==='output'?'生成文件':'附件'}</Tag>
      <Button type="link" size="small" icon={<DownloadOutlined/>} onClick={()=>void download(file)}>{file.name}</Button>
      {file.receipt&&<small className="hy-muted">已填 {file.receipt.written.length} 项{file.receipt.missing.length?` · 待补充：${file.receipt.missing.join('、')}`:''}{file.receipt.errors.length?` · ${file.receipt.errors.length} 项写入失败，详见填写记录`:''}</small>}
      {file.receipt&&<details><summary>填写记录</summary><div style={{maxHeight:200,overflow:'auto'}}><table><thead><tr><th>位置</th><th>填写值</th><th>数据来源</th></tr></thead><tbody>{file.receipt.written.map((item,index)=><tr key={index}><td>{item.sheet}!{item.cell}</td><td>{String(item.value??'')}</td><td>{sourceText(item.source)}</td></tr>)}</tbody></table>{file.receipt.errors.map((item,index)=><p key={index}>未写入：{item.reason}</p>)}<p>{file.receipt.formula_note}</p></div></details>}
    </div>)}
    {error&&<Alert type="error" message={error} action={<Button size="small" onClick={()=>setRefresh(value=>value+1)}>重新加载</Button>}/>}
  </div>
}
