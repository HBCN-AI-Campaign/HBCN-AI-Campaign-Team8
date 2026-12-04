import { AssistantLibrarySurface as Drawer } from './AssistantLibrarySurface'
import {useEffect,useRef,useState} from 'react'
import {Alert,Badge,Button,Empty,Input,List,Modal,Popconfirm,Select,Space,Tabs,Tag,Timeline,Typography,Upload} from 'antd'
import {ArrowLeftOutlined,FileTextOutlined,PlusOutlined,ReloadOutlined,UploadOutlined} from '@ant-design/icons'
import {useAuthStore} from '@/stores/auth'
import {ragApi,isRagLocator,ragScopeOptions,type PublicRagDocument,type PublicRagSubmission,type RagContent,type RagDocument,type RagScope,type RagSource} from './ragApi'
import {documentName as nameOf,documentStatus,documentGuidance,eventTime,needsQualityCheck,processingDocument as processing,searchableDocument} from './knowledgeState'
import {useKnowledgeDocuments,usePublicKnowledgeDocuments} from './useKnowledgeDocuments'
import {KnowledgePdfPreview} from './KnowledgePdfPreview'
export {documentStatus} from './knowledgeState'

const failure=(e:unknown)=>e instanceof Error?e.message:'知识库请求失败'
const qualityReminder='部分内容尚未与原件核对'

function DocumentIdentifier({id}:{id:string}){
 return <div>资料编号：<Typography.Text style={{overflowWrap:'anywhere',userSelect:'all'}} copyable={{text:id,tooltips:[`复制资料编号 ${id}`,'编号已复制']}}>{id}</Typography.Text></div>
}

/** Reuses the authenticated locator as supplied; shared citations never become personal IDs. */
export function KnowledgeSource({source,onClose}:{source:RagSource;onClose:()=>void}){
 const [content,setContent]=useState<RagContent|null>(null),[error,setError]=useState(''),[sourceError,setSourceError]=useState(''),[url,setUrl]=useState(''),[isPdf,setIsPdf]=useState(false),[loading,setLoading]=useState(true),[sourceLoading,setSourceLoading]=useState(true)
 const [version,setVersion]=useState(0)
 useEffect(()=>{
   let current=true,objectUrl=''
   const controllers=[new AbortController(),new AbortController()]
   setLoading(true);setSourceLoading(true);setContent(null);setError('');setSourceError('');setUrl('');setIsPdf(false)
   const supplied=[source.reader_url,source.source_url].find(isRagLocator)
   const root=supplied?supplied.replace(/\/(?:content|source)(?:\?.*)?$/,''):source.document_id?'/api/assistant/v1/rag/documents/'+encodeURIComponent(source.document_id):null
   const reader=source.reader_url||(root?root+'/content'+(source.chunk_id?'?chunk_id='+encodeURIComponent(source.chunk_id):''):null)
   const original=source.source_url||(root?root+'/source':null)
   void (async()=>{
     try{
       if(!reader)throw new Error('引用未提供可读取的来源地址')
       const result=await ragApi.readLocator(reader,controllers[0].signal)
       if(current)setContent(result)
     }catch(cause){if(current)setError(failure(cause))}
     finally{if(current)setLoading(false)}
   })()
   void (async()=>{
     try{
       if(!original)throw new Error('引用未提供原件地址')
       const blob=await ragApi.sourceLocator(original,controllers[1].signal)
       if(!current)return
       if(!(blob instanceof Blob)||blob.size===0)throw new Error('服务未返回有效的原件文件，请重试读取。')
       objectUrl=URL.createObjectURL(blob)
       setUrl(objectUrl);setIsPdf(blob.type.split(';')[0].trim().toLowerCase()==='application/pdf')
     }catch(cause){if(current)setSourceError(failure(cause))}
     finally{if(current)setSourceLoading(false)}
   })()
   return()=>{current=false;controllers.forEach(controller=>controller.abort());if(objectUrl)URL.revokeObjectURL(objectUrl)}
 },[source.document_id,source.reader_url,source.source_url,source.chunk_id,version])
 return <Modal open title={source.document_name||content?.document?.name||'知识库来源'} footer={null} width={1100} onCancel={onClose} className="hy-knowledge-source">
   <div>
     {source.document_id&&<DocumentIdentifier id={source.document_id}/>}
     {content?.document?.sha256&&<p style={{overflowWrap:'anywhere'}}>版本 SHA-256：{content.document.sha256}</p>}
     {content?.document?.state==='withdrawn'&&<Alert type="info" message="已删除资料的历史原文，仅供追溯；不参与新的检索或审核。"/>}
     {error&&<Alert type="error" message={error} action={<Button size="small" onClick={()=>setVersion(v=>v+1)}>重试</Button>}/>}
     {content?.document&&needsQualityCheck(content.document)&&<Alert type="warning" message={qualityReminder} description="原件图像与解析文字可能存在差异，请结合原文使用。"/>}
     <div className="kl-source-columns">
       <section aria-label="原件读取结果">{sourceLoading?<div role="status">正在读取原件…</div>:sourceError?<Alert type="error" message={sourceError} action={<Button size="small" onClick={()=>setVersion(v=>v+1)}>重试读取原件</Button>}/>:url?<><a href={url} download={source.document_name||content?.document?.name||'知识库原件'}>下载原件</a>{isPdf?<KnowledgePdfPreview url={url} initialPage={source.page||1}/>:<p>此文件格式不支持直接预览，请下载原件查看。</p>}</>:null}</section>
       <section className="kl-source-text">
         {loading&&<div role="status">正在读取解析内容…</div>}
         {content?.focus?.text&&<blockquote>{content.focus.text}</blockquote>}
         {(content?.pages||[]).map((page,index)=><article key={index}><strong>{page.page?`第 ${page.page} 页`:page.section||'页码未标定'}</strong><p>{page.text||'未返回可显示文本'}</p></article>)}
         {!loading&&!error&&!content?.pages?.length&&<Empty description="暂无可显示的解析内容"/>}
       </section>
     </div>
     <p className="hy-muted">页码以返回来源为准；未提供有效坐标时无法定位到原文区域。</p>
   </div>
 </Modal>
}

export function KnowledgeLibrary({open,inline=false,onClose,sharedAvailable,onQueryShared}:{open:boolean;inline?:boolean;onClose:()=>void;sharedAvailable?:boolean;onQueryShared?:()=>void}){
 const [library,setLibrary]=useState('personal')
 const sharedReadOnly=import.meta.env.VITE_SHARED_KNOWLEDGE_READ_ONLY==='true'
 const role=useAuthStore(state=>state.role)
 const userId=useAuthStore(state=>state.userId)
 const {docs,loaded,loading,loadError,lastSynced,actionError,selected,setSelected,receiptDocument,uploadNotice,uploading,busy,pending,refresh,upload,mutate}=useKnowledgeDocuments(open&&library==='personal')
 const [query,setQuery]=useState(''),[scope,setScope]=useState<RagScope|'all'>('all'),[status,setStatus]=useState('all')
 const [uploadOpen,setUploadOpen]=useState(false),[uploadScope,setUploadScope]=useState<RagScope>('business_rules')
 const [source,setSource]=useState<RagSource|null>(null)
 const [submissions,setSubmissions]=useState<PublicRagSubmission[]>([]),[mySubmissions,setMySubmissions]=useState<PublicRagSubmission[]>([])
 const publicLibrary=usePublicKnowledgeDocuments(open&&library==='shared')
 const [publicQuery,setPublicQuery]=useState('')
 const publicTerms=publicQuery.trim().normalize('NFKC').toLocaleLowerCase().split(/\s+/).filter(Boolean)
 const publicVisible=publicLibrary.docs.filter(doc=>{
   const fields=doc as PublicRagDocument&Record<string,unknown>
   const text=['title','document_id','name','filename','document_no','code','keywords','scope','origin']
     .map(key=>typeof fields[key]==='string'?fields[key]:Array.isArray(fields[key])?fields[key].filter(item=>typeof item==='string').join(' '):'')
     .join(' ').normalize('NFKC').toLocaleLowerCase()
   return publicTerms.every(term=>text.includes(term))
 })
 const [workflowLoading,setWorkflowLoading]=useState(false),[workflowError,setWorkflowError]=useState('')
 const [workflowBusy,setWorkflowBusy]=useState(''),[rejecting,setRejecting]=useState<PublicRagSubmission|null>(null),[rejectReason,setRejectReason]=useState('')
 const [submitNotice,setSubmitNotice]=useState('')
 const workflowRequest=useRef(0)
 async function refreshWorkflow(){
   if(!open||sharedReadOnly)return
   const request=++workflowRequest.current
   setWorkflowLoading(true);setWorkflowError('')
   try{
     const reads:Promise<void>[]=[]
     if(role==='reviewer')reads.push(ragApi.publicSubmissions().then(rows=>{if(request===workflowRequest.current)setSubmissions(rows)}))
     if(library==='personal'&&(role==='operator'||role==='reviewer'))reads.push(ragApi.myPublicSubmissions().then(rows=>{if(request===workflowRequest.current)setMySubmissions(rows)}))
     await Promise.all(reads)
   }catch(cause){if(request===workflowRequest.current)setWorkflowError(failure(cause))}
   finally{if(request===workflowRequest.current)setWorkflowLoading(false)}
 }
 useEffect(()=>{void refreshWorkflow();return()=>{workflowRequest.current++}},[open,library,role,userId])
 useEffect(()=>{setSource(null);setMySubmissions([]);setSubmissions([]);setRejecting(null);setSubmitNotice('');setPublicQuery('')},[userId])
 useEffect(()=>{
   if(!open){setSource(null);setUploadOpen(false)}
 },[open])
 useEffect(()=>{
   if(uploadNotice?.kind==='accepted'||uploadNotice?.kind==='duplicate')setUploadOpen(false)
 },[uploadNotice])
 const detail=docs.find(doc=>doc.id===selected)||(receiptDocument?.id===selected?receiptDocument:undefined)
 const currentSubmission=detail?mySubmissions.find(item=>item.personal_document_id===detail.id):undefined
 const showDetail=library==='personal'&&Boolean(selected)
 const visible=docs.filter(doc=>(scope==='all'||doc.scope===scope)&&`${nameOf(doc)} ${doc.id}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())&&(status==='all'||status==='ready'&&searchableDocument(doc)||status==='processing'&&processing(doc)||status==='failed'&&doc.state==='failed'||status==='other'&&!processing(doc)&&!searchableDocument(doc)))
 const openSource=(doc:RagDocument)=>setSource({document_id:doc.id,document_name:nameOf(doc)})
 const filtered=Boolean(query.trim())||scope!=='all'||status!=='all'
 const canApply=!sharedReadOnly&&(role==='operator'||role==='reviewer')
 const submissionFor=(doc:RagDocument)=>mySubmissions.find(item=>item.personal_document_id===doc.id)
 const applicationLabels:Record<string,string>={pending:'待审批',publishing:'发布中',published:'已加入公共库',rejected:'重新申请'}
 const applicationLabel=(doc:RagDocument)=>applicationLabels[submissionFor(doc)?.status||'']||'申请加入公共知识库'
 const applyPublic=async(doc:RagDocument)=>{
   if(sharedReadOnly)return
   setWorkflowBusy(doc.id);setWorkflowError('');setSubmitNotice('')
   try{const result=await ragApi.submitPublic(doc.id);setMySubmissions(rows=>[result,...rows.filter(row=>row.personal_document_id!==doc.id)]);setSubmitNotice('资料已提交给 Checker 审批，批准并完成入库前不会进入公共知识库。')}
   catch(cause){setWorkflowError(failure(cause))}finally{setWorkflowBusy('')}
 }
 const applicationButton=(doc:RagDocument)=><Button key="apply" type="primary" size="small" disabled={Boolean(workflowBusy)||!searchableDocument(doc)||['pending','publishing','published'].includes(submissionFor(doc)?.status||'')} loading={workflowBusy===doc.id} onClick={()=>void applyPublic(doc)}>{applicationLabel(doc)}</Button>
 const deletionDescription='删除后退出当前目录和新检索；历史记录保留。已有案件需显式重审，不会自动重新审核。'
 const deletePersonalButton=(doc:RagDocument)=><Popconfirm key="delete" title="删除这份个人资料？" description={deletionDescription} okText="删除" cancelText="取消" onConfirm={()=>mutate(()=>ragApi.deleteDocument(doc))}>
   <Button danger size="small" disabled={busy||!doc.sha256}>删除</Button>
 </Popconfirm>
 const deleteSharedButton=(doc:PublicRagDocument)=>!sharedReadOnly&&role==='reviewer'?<Popconfirm key="delete" title="删除这份公共资料？" description={deletionDescription} okText="删除" cancelText="取消" onConfirm={async()=>{
   setWorkflowBusy(doc.document_id);setWorkflowError('')
   try{await ragApi.deleteSharedDocument(doc);publicLibrary.remove(doc.document_id);setSubmitNotice('公共资料已删除；已有审核和引用保留，案件需显式重审。')}
   catch(cause){setWorkflowError(failure(cause));await publicLibrary.refresh()}
   finally{setWorkflowBusy('')}
 }}><Button danger size="small" disabled={Boolean(workflowBusy)||!doc.content_sha256}>删除</Button></Popconfirm>:null
 const uploadFeedback=uploadNotice&&<Alert className="kl-upload-feedback" showIcon
   type={uploadNotice.kind==='rejected'?'error':uploadNotice.kind==='unknown'?'warning':'info'}
   message={uploadNotice.kind==='uploading'?'正在发送文件，等待服务接收回执':uploadNotice.kind==='withdrawn'?'该资料已删除，重新添加':uploadNotice.kind==='duplicate'?'已复用服务器中的同一文件':uploadNotice.kind==='accepted'?'文件已接收；入库结果以服务状态为准':uploadNotice.kind==='rejected'?'上传未完成':'尚未确认文件是否已接收'}
   description={<><strong className="kl-upload-name">{uploadNotice.name}</strong>
     {uploadNotice.reason&&<p>{uploadNotice.reason}</p>}
     {uploadNotice.kind==='uploading'&&<p>收起面板不会取消本页的上传请求。接收回执返回前请勿刷新页面或重复上传。</p>}
     {uploadNotice.kind==='unknown'&&<p>请先刷新文件列表核对接收结果。{uploadNotice.sha256?'系统按资料范围与文件摘要匹配，不会自动重复上传。':'本次未取得本地文件摘要，请核对列表记录后再决定是否重新选择文件。'}</p>}
     {uploadNotice.kind==='duplicate'&&<p>本次没有重复发起解析或索引；已有文件的当前状态显示在详情中。</p>}
   </>}
   action={uploadNotice.kind==='withdrawn'&&receiptDocument?<Button size="small" loading={busy} onClick={()=>void mutate(()=>ragApi.restoreDocument(receiptDocument))}>重新添加</Button>:uploadNotice.kind==='unknown'?<Button size="small" loading={loading} onClick={()=>void refresh()}>核对接收结果</Button>:undefined}/>
 return <>
   <Drawer inline={inline} className={showDetail?'hy-knowledge-detail':'hy-knowledge-drawer'} title={showDetail?<Space><Button type="text" aria-label="返回文件列表" icon={<ArrowLeftOutlined/>} onClick={()=>setSelected(null)}/>个人文件详情</Space>:'知识库'} width="min(520px, 100vw)" open={open} onClose={onClose}>
     {!showDetail&&<Tabs activeKey={library} onChange={value=>{setLibrary(value);setSelected(null);setUploadOpen(false)}} items={[
       {key:'personal',label:'个人知识库'},{key:'shared',label:'公共知识库'},
       ...(!sharedReadOnly&&role==='reviewer'?[{key:'approvals',label:<Badge count={submissions.filter(item=>item.status==='pending').length} offset={[8,-2]}>待审批</Badge>}]:[]),
     ]}/>}
     {workflowError&&<Alert type="error" showIcon message={workflowError} action={<Button size="small" onClick={()=>void refreshWorkflow()}>重试</Button>}/>}
     {submitNotice&&<Alert type="success" showIcon closable message={submitNotice} onClose={()=>setSubmitNotice('')}/>}
     {!sharedReadOnly&&library==='approvals'?<section className="kl-public-approvals">
       <div className="kl-search"><strong>公共资料申请</strong><Button aria-label="刷新待审批" icon={<ReloadOutlined/>} loading={workflowLoading} onClick={()=>void refreshWorkflow()}>刷新</Button></div>
       <p className="hy-muted">批准后，原件复制到公共知识库；公共入库完成前不会发布。</p>
       <List loading={workflowLoading} dataSource={submissions} locale={{emptyText:<Empty description="当前没有待审批申请"/>}} renderItem={item=><List.Item actions={[
         <Button key="source" onClick={()=>setSource({document_id:item.personal_document_id,document_name:item.title,reader_url:item.reader_url,source_url:item.source_url})}>查看原件</Button>,
         <Button key="reject" disabled={workflowBusy===item.submission_id} onClick={()=>{setRejecting(item);setRejectReason('')}}>退回</Button>,
         <Button key="approve" type="primary" loading={workflowBusy===item.submission_id} onClick={async()=>{setWorkflowBusy(item.submission_id);setWorkflowError('');try{const done=await ragApi.approvePublic(item.submission_id);if(done.status!=='published'||!done.shared_document_id||done.content_sha256!==item.content_sha256)throw new Error('公共资料尚未完成入库或版本摘要不匹配，未发布');setSubmissions(rows=>rows.filter(row=>row.submission_id!==item.submission_id));await refreshWorkflow()}catch(cause){await refreshWorkflow();setWorkflowError(failure(cause))}finally{setWorkflowBusy('')}}}>批准并发布</Button>,
       ]}><List.Item.Meta avatar={<FileTextOutlined className="kl-file-icon"/>} title={item.title} description={<><span>{ragScopeOptions.find(option=>option.value===item.scope)?.label||item.scope}</span><Tag color="gold">待审批</Tag><div>SHA-256：{item.content_sha256}</div><div>申请人编号：{item.applicant_id}</div></>}/></List.Item>}/>
     </section>:library==='shared'?<section className="kl-shared-library">
       <h3>团队公共资料</h3>
       {sharedReadOnly&&<Alert type="info" showIcon message="本地验证连接为只读，可检索和查看原文"/>}
       {canApply&&<><Button onClick={()=>{setLibrary('personal');setSelected(null)}}>申请加入公共知识库</Button><p className="hy-muted">从个人知识库选择已入库文件提交，Checker 批准后发布。</p></>}
       <p>行内制度、业务规则等团队资料可通过助手检索。提出具体问题后，查看答复中的参考依据及原文。</p>
       <Badge status={sharedAvailable===true?'success':sharedAvailable===false?'warning':'default'} text={sharedAvailable===true?'公共知识库已连接':sharedAvailable===false?'公共知识库暂不可用':'公共知识库连接状态待确认'}/>
       <p className="hy-muted">助手按当前会话权限查询资料，实际范围会在输入区显示。</p>
       <div className="kl-search"><Input.Search aria-label="搜索公共库文件" placeholder="文件名称、关键词或资料编号" allowClear value={publicQuery} onChange={event=>setPublicQuery(event.target.value)}/><Button aria-label="刷新公共资料" icon={<ReloadOutlined/>} loading={publicLibrary.loading} onClick={()=>void publicLibrary.refresh()}>刷新</Button></div>
       {publicLibrary.error&&<Alert type="error" message={publicLibrary.error} description={publicLibrary.loaded?'以下为上次成功同步的目录。':'公共资料目录尚未加载成功。'} action={<Button size="small" onClick={()=>void publicLibrary.refresh()}>重新加载公共目录</Button>}/>}
       <p role="status" aria-label="公共目录同步状态">{publicLibrary.loading?'正在读取完整公共目录…':publicLibrary.error?'目录同步失败，请重新加载。':publicLibrary.loaded?`当前显示 ${publicVisible.length} / ${publicLibrary.docs.length} 个公共文件`:'等待加载公共目录。'}{publicLibrary.lastSynced&&` 最近成功同步：${eventTime(publicLibrary.lastSynced)}`}</p>
       <p className="hy-muted">搜索匹配完整目录中的文件名称、关键词与已有编号；正文内容请通过助手检索。</p>
       <List loading={publicLibrary.loading} dataSource={publicVisible} locale={{emptyText:<Empty description={publicLibrary.error?'公共目录同步失败，请重新加载':!publicLibrary.loaded?'正在读取公共目录…':publicTerms.length?'没有符合当前搜索条件的公共文件':'暂无公共资料'}/>}} renderItem={item=><List.Item actions={[<Button key="source" disabled={item.state==='failed'||item.state==='withdrawn'} onClick={()=>setSource({document_id:item.document_id,document_name:item.title,reader_url:`/api/assistant/v1/rag/library/documents/${item.document_id}/content`,source_url:`/api/assistant/v1/rag/library/documents/${item.document_id}/source`})}>查看原文</Button>,deleteSharedButton(item)]}><List.Item.Meta title={item.title} description={<><Tag>{(item.source_kind||item.origin)==='system'?'系统初始化资料':item.source_kind==='published'?'已审批公共资料':(item.source_kind||item.origin)==='legacy'?'历史导入':'公共资料'}</Tag><Tag color={item.retrievable===true?'green':'orange'}>{item.retrievable===true?'可检索':item.state==='failed'?'入库失败':item.retrievable===false?'暂不可检索':'检索状态待确认'}</Tag>{item.origin&&<div>来源：{item.origin}</div>}<DocumentIdentifier id={item.document_id}/><div>版本 SHA-256：{item.content_sha256}</div></>}/></List.Item>}/>
       {onQueryShared ? <Button type="primary" onClick={onQueryShared}>向助手查询公共资料</Button>
         : <p className="hy-muted">公共资料请在关联任务或协作会话中查询。</p>}
     </section>:<>
     {!selected&&<p className="kl-library-description">管理你上传的个人资料。{!sharedReadOnly&&'可在文件旁申请加入公共知识库，由 Checker 审批发布。'}</p>}
     {loadError&&<Alert type="error" message={loadError} action={<Button size="small" loading={loading} onClick={()=>void refresh()}>重新加载</Button>}/>}
     {actionError&&<Alert type="error" message={actionError} description="操作结果以同步后的服务状态为准；未自动重复执行。"/>}
     {!uploadOpen&&uploadFeedback}
     <div className="kl-sync-status" role="status" aria-label="知识库同步状态">
       {loading?'正在同步服务器状态…':loadError?'自动刷新已暂停，请重新加载。':pending?'后台处理中，状态自动刷新。':'当前列表同步完成。'}
       {lastSynced&&<span>最近成功同步：{eventTime(lastSynced)}{loadError?'（以下为上次结果）':''}</span>}
     </div>
     {detail?<>
       <h2 className="kl-detail-name">{nameOf(detail)}</h2><Tag color={documentStatus(detail).color}>{documentStatus(detail).label}</Tag>
       <DocumentIdentifier id={detail.id}/>
       {detail.sha256&&<p style={{overflowWrap:'anywhere'}}>版本 SHA-256：{detail.sha256}</p>}
       <p className="kl-detail-guidance">{documentGuidance(detail)}</p>
       {!docs.some(doc=>doc.id===detail.id)&&<Alert type="info" message="列表暂未同步此文件，当前显示服务接收回执。"/>}
       <p className="hy-muted">{ragScopeOptions.find(item=>item.value===detail.scope)?.label||detail.scope||'资料范围未返回'} · {typeof detail.page_count==='number'?detail.page_count+' 页':detail.section_count?detail.section_count+' 个章节':'页数未返回'} · {typeof detail.chunk_count==='number'?detail.chunk_count+' 个片段':'片段数未返回'}</p>
       {detail.error&&<Alert type="error" message={detail.error}/>}
       {detail.state==='failed'&&!detail.error&&<Alert type="error" message="服务返回入库失败，但未提供具体原因。"/>}
       {needsQualityCheck(detail)&&<Alert type="warning" message={qualityReminder} description="检索内容可供参考，涉及原件图像或文字识别差异时请核对原文。"/>}
       {canApply&&<div className="kl-public-submit">
         {currentSubmission?.status==='pending'&&<Alert type="info" message="已提交公共库审批，等待 Checker 处理。"/>}
         {currentSubmission?.status==='publishing'&&<Alert type="info" message="Checker 正在发布，公共资料入库完成后才会开放检索。"/>}
         {currentSubmission?.status==='published'&&<Alert type="success" message="已发布到公共知识库。"/>}
         {currentSubmission?.status==='rejected'&&<Alert type="warning" message="申请已退回" description={currentSubmission.rejection_reason||'请核对资料后重新申请。'}/>}
         {applicationButton(detail)}
         {!searchableDocument(detail)&&<span className="hy-muted">资料处理完成且可检索后才能申请。</span>}
       </div>}
       <div className="kl-process" aria-label="服务处理记录"><Timeline items={(detail.events||[]).map((event,index)=>({color:event.stage==='failed'?'red':processing(detail)&&index===(detail.events||[]).length-1?'blue':'gray',children:<><strong>{event.label}</strong><div>{eventTime(event.at)}</div></>}))}/>{!detail.events?.length&&<p>服务未返回处理事件</p>}</div>
       <Space wrap className="kl-detail-actions">
         <Button aria-label="刷新入库状态" loading={loading} icon={<ReloadOutlined/>} onClick={()=>void refresh()}>刷新状态</Button>
         <Button disabled={detail.source_available===false} onClick={()=>openSource(detail)}>查看原文</Button>
         {detail.state==='failed'&&<Button loading={busy} onClick={()=>void mutate(()=>ragApi.retry(detail.id))}>重试入库</Button>}
         {detail.state==='ready'&&typeof detail.retrieval_enabled==='boolean'&&<Button loading={busy} disabled={!detail.sha256} onClick={()=>void mutate(()=>ragApi.retrievalEnabled(detail,detail.retrieval_enabled===false))}>{detail.retrieval_enabled===false?'启用检索':'停用检索'}</Button>}
         {deletePersonalButton(detail)}
       </Space>
     </>:selected?<Empty description={loading?'正在同步文件状态…':'本次列表未找到该文件，请返回文件列表核对。'}/>:<>
       <div className="kl-overview"><div><strong>{loaded?docs.length:'—'}</strong><span>个人文件</span></div><div><strong>{loaded?docs.filter(searchableDocument).length:'—'}</strong><span>可检索</span></div><div><strong>{loaded?docs.filter(processing).length:'—'}</strong><span>处理中</span></div></div>
       <div className="kl-search"><Input.Search aria-label="搜索库内文件名" placeholder="文件名或资料编号" allowClear value={query} onChange={event=>setQuery(event.target.value)}/><Button aria-label="文件入库" type="primary" icon={<PlusOutlined/>} disabled={uploading} onClick={()=>setUploadOpen(true)}>文件入库</Button><Button aria-label="刷新文件列表" icon={<ReloadOutlined/>} loading={loading} onClick={()=>void refresh()}/></div>
       <Space className="kl-filter" wrap><Select aria-label="文件资料范围" value={scope} onChange={setScope} options={[{value:'all',label:'全部范围'},...ragScopeOptions]} style={{width:155}}/><Select aria-label="入库状态" value={status} onChange={setStatus} options={[{value:'all',label:'全部状态'},{value:'ready',label:'可检索'},{value:'processing',label:'处理中'},{value:'failed',label:'入库失败'},{value:'other',label:'其他状态'}]} style={{width:130}}/></Space>
       {loaded&&<p className="kl-list-count">当前显示 {visible.length} / {docs.length} 个文件；上方统计包含全部范围与状态。</p>}
       <List className="kl-documents" loading={loading} dataSource={visible} locale={{emptyText:loadError?'文档列表尚未同步，请重新加载':!loaded?'正在读取文件列表…':filtered?'没有符合当前搜索或筛选条件的文件':'个人知识库还没有文件'}} renderItem={doc=><List.Item actions={[<Button key="details" size="small" onClick={()=>setSelected(doc.id)}>详情</Button>,...(canApply?[applicationButton(doc)]:[]),deletePersonalButton(doc)]}><List.Item.Meta avatar={<FileTextOutlined className="kl-file-icon"/>} title={<span className="kl-filename" title={nameOf(doc)}>{nameOf(doc)}</span>} description={<><DocumentIdentifier id={doc.id}/><span>{ragScopeOptions.find(item=>item.value===doc.scope)?.label||doc.scope}</span><Tag color={documentStatus(doc).color}>{documentStatus(doc).label}</Tag>{needsQualityCheck(doc)&&<Tag color="orange">待原文核对</Tag>}{doc.state==='failed'&&<p className="kl-row-error">{doc.error||'服务未提供具体失败原因，请查看详情。'}</p>}</>}/></List.Item>}/>
     </>}
     </>}
   </Drawer>
   <Modal className="hy-knowledge-upload" open={uploadOpen&&open} title="文件入库" onCancel={()=>setUploadOpen(false)} footer={uploading?<Button onClick={()=>setUploadOpen(false)}>收起上传窗口</Button>:null}>
     {uploadFeedback}
     <Select aria-label="上传资料范围" value={uploadScope} onChange={setUploadScope} options={ragScopeOptions} disabled={uploading} style={{width:'100%',marginBottom:16}}/>
     <Upload.Dragger disabled={uploading} showUploadList={false} beforeUpload={file=>{void upload(file,uploadScope);return false}}><p><UploadOutlined/></p><p>{uploading?'正在上传，请稍候…':'点击选择文件，或拖入文件'}</p><p className="hy-muted">资料保存到个人知识库 · 单个文件不超过 50 MB</p></Upload.Dragger>
     <p className="kl-footnote">上传接收后由后台解析和建立索引，只有状态为「可检索」时才能参与问答。当前服务未提供取消入库接口。</p>
   </Modal>
   <Modal open={!sharedReadOnly&&Boolean(rejecting)} title="退回公共资料申请" okText="确认退回" cancelText="取消" okButtonProps={{disabled:!rejectReason.trim(),loading:Boolean(workflowBusy)}} onCancel={()=>setRejecting(null)} onOk={async()=>{if(!rejecting||!rejectReason.trim())return;setWorkflowBusy(rejecting.submission_id);setWorkflowError('');try{await ragApi.rejectPublic(rejecting.submission_id,rejectReason.trim());setRejecting(null);setSubmissions(rows=>rows.filter(row=>row.submission_id!==rejecting.submission_id));await refreshWorkflow()}catch(cause){await refreshWorkflow();setWorkflowError(failure(cause))}finally{setWorkflowBusy('')}}}><Input.TextArea rows={4} maxLength={1000} value={rejectReason} onChange={event=>setRejectReason(event.target.value)} placeholder="说明退回原因"/></Modal>
   {source&&<KnowledgeSource source={source} onClose={()=>setSource(null)}/>}
 </>
}
