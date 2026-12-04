import {act,fireEvent,render,screen,waitFor} from '@testing-library/react'
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import {KnowledgeLibrary} from '@/assistant/KnowledgeLibrary'
import {useAuthStore} from '@/stores/auth'
import {ragApi} from '@/assistant/ragApi'

vi.mock('@/assistant/useKnowledgeDocuments',async original=>{
  const React=await import('react')
  const {useAuthStore}=await import('@/stores/auth')
  return {...await original<typeof import('@/assistant/useKnowledgeDocuments')>(),useKnowledgeDocuments:()=>{
    const role=useAuthStore(state=>state.role)
    const [selected,setSelected]=React.useState<string|undefined>(role==='reviewer'?undefined:'doc-1')
    return {
      docs:[{id:'doc-1',name:'sanctions.pdf',scope:'law',state:'ready',retrievable:true,retrieval_enabled:true,sha256:'a'.repeat(64),chunk_count:2,page_count:1,events:[]}],
      loaded:true,loading:false,loadError:'',lastSynced:null,actionError:'',selected,setSelected,receiptDocument:null,
      uploadNotice:null,uploading:false,busy:false,pending:false,refresh:vi.fn(),upload:vi.fn(),mutate:(operation:()=>Promise<unknown>)=>operation(),
    }
  }}
})
vi.mock('@/assistant/KnowledgePdfPreview',()=>({KnowledgePdfPreview:()=>null}))
vi.mock('@/assistant/ragApi',async original=>({...await original<typeof import('@/assistant/ragApi')>(),ragApi:{
  myPublicSubmissions:vi.fn(),publicSubmissions:vi.fn(),publicDocuments:vi.fn(),submitPublic:vi.fn(),approvePublic:vi.fn(),rejectPublic:vi.fn(),
  readLocator:vi.fn(),sourceLocator:vi.fn(),deleteDocument:vi.fn(),deleteSharedDocument:vi.fn(),
}}))
vi.mock('antd',async original=>{
  const React=await import('react')
  const {Typography}=await original<typeof import('antd')>()
  const Button=({children,onClick,disabled,loading,...props}:any)=>React.createElement('button',{...props,onClick,disabled:disabled||loading},children)
  const Alert=({message,description,action}:any)=>React.createElement('div',{role:'alert'},message,description,action)
  const Empty=({description}:any)=>React.createElement('div',{},description)
  const Badge=({children,count}:any)=>React.createElement('span',{},children,count?` ${count}`:'')
  const Tabs=({items,onChange,activeKey}:any)=>React.createElement('nav',{},items.map((item:any)=>React.createElement('button',{key:item.key,onClick:()=>onChange(item.key),'aria-current':activeKey===item.key},item.label)))
  const List:any=({dataSource,renderItem,locale}:any)=>React.createElement('div',{},dataSource.length?dataSource.map((item:any,index:number)=>React.createElement(React.Fragment,{key:index},renderItem(item))):locale?.emptyText)
  List.Item=({children,actions}:any)=>React.createElement('article',{},children,...(actions||[]))
  List.Item.Meta=({title,description}:any)=>React.createElement('div',{},title,description)
  const Modal=({open,title,children,onOk,okText='确定',okButtonProps={},onCancel}:any)=>open?React.createElement('div',{role:'dialog'},title,children,React.createElement('button',{onClick:onCancel},'取消'),React.createElement('button',{onClick:onOk,disabled:okButtonProps.disabled||okButtonProps.loading},okText)):null
  const Input:any=()=>null
  Input.Search=({value,onChange,placeholder,...props}:any)=>React.createElement('input',{'aria-label':props['aria-label'],value,onChange,placeholder});Input.TextArea=({value,onChange,placeholder}:any)=>React.createElement('textarea',{value,onChange,placeholder})
  const Popconfirm=({children,onConfirm,title}:any)=>{
    const [open,setOpen]=React.useState(false)
    return React.createElement('div',{},React.cloneElement(children,{onClick:()=>setOpen(true)}),open&&React.createElement('div',{role:'dialog'},title,React.createElement('button',{onClick:onConfirm},'确认删除')))
  }
  const components={Alert,Badge,Button,Empty,Input,List,Modal,Popconfirm,Select:()=>null,Space:({children}:any)=>React.createElement('div',{},children),Tabs,Tag:({children}:any)=>React.createElement('span',{},children),Timeline:()=>null,Typography,Upload:{Dragger:({children}:any)=>React.createElement('div',{},children)}}
  return {...components,default:components}
})
vi.mock('@ant-design/icons',()=>({ArrowLeftOutlined:()=>null,FileTextOutlined:()=>null,PlusOutlined:()=>null,ReloadOutlined:()=>null,UploadOutlined:()=>null}))

const submission={submission_id:'sub-1',document_id:'doc-1',personal_document_id:'doc-1',content_sha256:'a'.repeat(64),title:'sanctions.pdf',scope:'law',status:'pending',source_url:'/api/assistant/v1/rag/public-submissions/sub-1/source',reader_url:'/api/assistant/v1/rag/public-submissions/sub-1/content'} as const
beforeEach(()=>{
  vi.resetAllMocks()
  useAuthStore.getState().setAuth('test-token','operator','Maker',1)
  vi.mocked(ragApi.myPublicSubmissions).mockResolvedValue([])
  vi.mocked(ragApi.publicSubmissions).mockResolvedValue([submission])
  vi.mocked(ragApi.publicDocuments).mockResolvedValue([])
  vi.mocked(ragApi.submitPublic).mockResolvedValue(submission)
  vi.mocked(ragApi.approvePublic).mockResolvedValue({...submission,status:'published',document_id:'shared-1',shared_document_id:'shared-1'})
  vi.mocked(ragApi.rejectPublic).mockResolvedValue({...submission,status:'rejected'})
})
afterEach(()=>{vi.unstubAllEnvs();useAuthStore.getState().logout()})

describe('public RAG approval controls',()=>{
  it('keeps the local shared connection read-only while preserving personal controls and exact source access',async()=>{
    vi.stubEnv('VITE_SHARED_KNOWLEDGE_READ_ONLY','true')
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    vi.mocked(ragApi.publicDocuments).mockResolvedValue([{document_id:'shared-readonly',title:'只读公共原件',content_sha256:'a'.repeat(64),status:'published',retrievable:true}])
    vi.mocked(ragApi.readLocator).mockResolvedValue({document:{id:'shared-readonly'},pages:[]})
    vi.mocked(ragApi.sourceLocator).mockRejectedValue(new Error('fixture source unavailable'))
    const query=vi.fn()
    render(<KnowledgeLibrary inline open onClose={()=>{}} onQueryShared={query}/>)
    expect(screen.getByRole('button',{name:'删除'})).toBeTruthy()
    expect(screen.getByRole('button',{name:'文件入库'})).toBeTruthy()
    expect(screen.queryByRole('button',{name:'申请加入公共知识库'})).toBeNull()
    fireEvent.click(screen.getByRole('button',{name:'详情'}))
    expect(screen.queryByRole('button',{name:'申请加入公共知识库'})).toBeNull()
    expect(screen.getByRole('button',{name:'删除'})).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:'返回文件列表'}))
    expect(screen.queryByRole('button',{name:/^待审批/})).toBeNull()
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    await screen.findByText('只读公共原件')
    expect(screen.getByText('本地验证连接为只读，可检索和查看原文')).toBeTruthy()
    expect(screen.queryByRole('button',{name:'删除'})).toBeNull()
    expect(screen.queryByRole('button',{name:'申请加入公共知识库'})).toBeNull()
    expect(screen.queryByRole('button',{name:'批准并发布'})).toBeNull()
    fireEvent.click(screen.getByRole('button',{name:'向助手查询公共资料'}))
    expect(query).toHaveBeenCalledOnce()
    fireEvent.click(screen.getByRole('button',{name:'查看原文'}))
    await waitFor(()=>expect(ragApi.readLocator).toHaveBeenCalledWith('/api/assistant/v1/rag/library/documents/shared-readonly/content',expect.any(AbortSignal)))
    expect(ragApi.publicSubmissions).not.toHaveBeenCalled()
    expect(ragApi.myPublicSubmissions).not.toHaveBeenCalled()
    for(const call of [ragApi.deleteSharedDocument,ragApi.submitPublic,ragApi.approvePublic,ragApi.rejectPublic]) expect(call).not.toHaveBeenCalled()
  })

  it('searches the full public catalogue by name, keywords and existing ID, clears, and opens that exact public source',async()=>{
    const rows=Array.from({length:121},(_,index)=>({document_id:`shared-${index}`,title:`通知 ${index}`,content_sha256:'a'.repeat(64),status:'published'}))
    rows[120]={document_id:'manual-2026-121',title:'贷款操作手册 V3.2',content_sha256:'b'.repeat(64),status:'published'}
    vi.mocked(ragApi.publicDocuments).mockResolvedValue(rows)
    vi.mocked(ragApi.readLocator).mockResolvedValue({document:{id:'manual-2026-121',sha256:'b'.repeat(64)},pages:[]})
    vi.mocked(ragApi.sourceLocator).mockRejectedValue(new Error('fixture original unavailable'))
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'返回文件列表'}))
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    await screen.findByText('贷款操作手册 V3.2')
    const search=screen.getByRole('textbox',{name:'搜索公共库文件'})
    fireEvent.change(search,{target:{value:'贷款 V3.2'}})
    expect(screen.getAllByRole('button',{name:'查看原文'})).toHaveLength(1)
    fireEvent.change(search,{target:{value:'MANUAL-2026-121'}})
    expect(screen.getByText('贷款操作手册 V3.2')).toBeTruthy()
    fireEvent.click(screen.getByRole('button',{name:'查看原文'}))
    await waitFor(()=>expect(ragApi.readLocator).toHaveBeenCalledWith('/api/assistant/v1/rag/library/documents/manual-2026-121/content',expect.any(AbortSignal)))
    expect(ragApi.sourceLocator).toHaveBeenCalledWith('/api/assistant/v1/rag/library/documents/manual-2026-121/source',expect.any(AbortSignal))
    expect((await screen.findAllByText('版本 SHA-256：'+'b'.repeat(64))).length).toBeGreaterThan(0)
    fireEvent.change(search,{target:{value:'不存在的关键词'}})
    expect(screen.getByText('没有符合当前搜索条件的公共文件')).toBeTruthy()
    fireEvent.change(search,{target:{value:''}})
    expect(screen.getAllByRole('button',{name:'查看原文'})).toHaveLength(121)
    expect(ragApi.publicDocuments).toHaveBeenCalledTimes(1)
  })

  it('keeps public loading and failures distinct from an empty directory, and reloads without ingestion',async()=>{
    let reject!:(cause:Error)=>void
    vi.mocked(ragApi.publicDocuments).mockReturnValueOnce(new Promise((_,fail)=>{reject=fail}))
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'返回文件列表'}))
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    expect(screen.getByLabelText('公共目录同步状态').textContent).toContain('正在读取完整公共目录')
    expect(screen.queryByText('暂无公共资料')).toBeNull()
    await act(async()=>reject(new Error('目录连接失败')))
    expect(screen.getByRole('alert').textContent).toContain('目录连接失败')
    expect(screen.queryByText('暂无公共资料')).toBeNull()
    vi.mocked(ragApi.publicDocuments).mockResolvedValue([])
    fireEvent.click(screen.getByRole('button',{name:'重新加载公共目录'}))
    expect(await screen.findByText('暂无公共资料')).toBeTruthy()
    expect(ragApi.submitPublic).not.toHaveBeenCalled()
  })

  it('loads the public catalogue independently of an unfinished Checker approval queue',async()=>{
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    vi.mocked(ragApi.publicSubmissions).mockReturnValue(new Promise(()=>{}))
    vi.mocked(ragApi.publicDocuments).mockResolvedValue([{document_id:'public-1',title:'已发布通知',content_sha256:'a'.repeat(64),status:'published'}])
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    expect(await screen.findByText('已发布通知')).toBeTruthy()
    expect(screen.getByLabelText('公共目录同步状态').textContent).toContain('当前显示 1 / 1')
  })

  it('discards an old public directory reply after changing account',async()=>{
    let resolve!:(rows:any[])=>void
    vi.mocked(ragApi.publicDocuments).mockReturnValueOnce(new Promise(done=>{resolve=done})).mockResolvedValue([])
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'返回文件列表'}))
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    await act(async()=>useAuthStore.getState().setAuth('new-token','operator','Other',7))
    await act(async()=>resolve([{document_id:'old',title:'旧账号迟到结果',content_sha256:'a'.repeat(64),status:'published'}]))
    expect(screen.queryByText('旧账号迟到结果')).toBeNull()
    expect(await screen.findByText('暂无公共资料')).toBeTruthy()
  })

  it('deletes personal material only after explicit confirmation',async()=>{
    vi.mocked(ragApi.deleteDocument).mockResolvedValue({document:{id:'doc-1',state:'withdrawn'}})
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'删除'}))
    expect(ragApi.deleteDocument).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button',{name:'确认删除'}))
    await waitFor(()=>expect(ragApi.deleteDocument).toHaveBeenCalledWith(expect.objectContaining({id:'doc-1',sha256:'a'.repeat(64)})))
  })
  it('shows public deletion only for Checker and removes the confirmed row',async()=>{
    vi.mocked(ragApi.publicDocuments).mockResolvedValue([{document_id:'shared-1',title:'受控资料',content_sha256:'a'.repeat(64),status:'published'}])
    vi.mocked(ragApi.deleteSharedDocument).mockResolvedValue({document:{id:'shared-1',state:'withdrawn'}})
    const view=render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'返回文件列表'}))
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    await screen.findByText('受控资料')
    expect(screen.queryByRole('button',{name:'删除'})).toBeNull()
    view.unmount()
    useAuthStore.getState().setAuth('reviewer-token','reviewer','Checker',2)
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    await screen.findByText('受控资料')
    fireEvent.click(screen.getByRole('button',{name:'删除'}))
    fireEvent.click(screen.getByRole('button',{name:'确认删除'}))
    await waitFor(()=>expect(ragApi.deleteSharedDocument).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({document_id:'shared-1'})))
    await waitFor(()=>expect(screen.queryByText('受控资料')).toBeNull())
  })
  it('shows and copies the existing personal UUID from detail and list',async()=>{
    const clipboardDescriptor=Object.getOwnPropertyDescriptor(navigator,'clipboard')
    const commandDescriptor=Object.getOwnPropertyDescriptor(document,'execCommand')
    try{
    Object.defineProperty(navigator,'clipboard',{configurable:true,value:undefined})
    const copied:string[]=[]
    const copy=vi.fn(()=>{copied.push(document.getSelection()?.toString()||'');return true})
    Object.defineProperty(document,'execCommand',{configurable:true,value:copy})
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'复制资料编号 doc-1'}))
    await waitFor(()=>expect(copy).toHaveBeenCalledWith('copy'))
    expect(copied).toEqual(['doc-1'])
    fireEvent.click(screen.getByRole('button',{name:'返回文件列表'}))
    expect(screen.getByRole('button',{name:'复制资料编号 doc-1'})).toBeTruthy()
    }finally{
      if(clipboardDescriptor)Object.defineProperty(navigator,'clipboard',clipboardDescriptor)
      else Reflect.deleteProperty(navigator,'clipboard')
      if(commandDescriptor)Object.defineProperty(document,'execCommand',commandDescriptor)
      else Reflect.deleteProperty(document,'execCommand')
    }
  })

  it('lists system and approved public files without inventing approval for system files',async()=>{
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    vi.mocked(ragApi.publicDocuments).mockResolvedValue([
      {document_id:'system-uuid',title:'系统规则原件',content_sha256:'b'.repeat(64),status:'published',source_kind:'system',state:'ready',retrievable:true},
      {document_id:'public-uuid',title:'公共名单',content_sha256:'c'.repeat(64),status:'published',source_kind:'published',state:'failed',retrievable:false},
      {document_id:'legacy-uuid',title:'历史规则Excel',content_sha256:'d'.repeat(64),status:'published',source_kind:'legacy',state:'ready',retrievable:true},
    ])
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    expect(await screen.findByText('系统初始化资料')).toBeTruthy()
    expect(screen.getByText('已审批公共资料')).toBeTruthy()
    expect(screen.getAllByText('可检索')).toHaveLength(2)
    expect(screen.getByText('历史导入')).toBeTruthy()
    expect(screen.getByText('入库失败')).toBeTruthy()
    expect(screen.getByRole('button',{name:'复制资料编号 system-uuid'})).toBeTruthy()
    expect(screen.queryByRole('button',{name:'批准并发布'})).toBeNull()
  })

  it('lets a Maker submit an eligible personal document',async()=>{
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    await waitFor(()=>expect(ragApi.myPublicSubmissions).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button',{name:'申请加入公共知识库'}))
    await waitFor(()=>expect(ragApi.submitPublic).toHaveBeenCalledWith('doc-1'))
    expect(await screen.findByText('资料已提交给 Checker 审批，批准并完成入库前不会进入公共知识库。')).toBeTruthy()
  })

  it('opens personal files from the public library and submits directly from the list',async()=>{
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    fireEvent.click(screen.getByRole('button',{name:'申请加入公共知识库'}))
    await waitFor(()=>expect(ragApi.myPublicSubmissions).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button',{name:'申请加入公共知识库'}))
    await waitFor(()=>expect(ragApi.submitPublic).toHaveBeenCalledExactlyOnceWith('doc-1'))
    expect(await screen.findByRole('button',{name:'待审批',exact:true})).toHaveProperty('disabled',true)
  })

  it('shows a published file without allowing another application',async()=>{
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    vi.mocked(ragApi.myPublicSubmissions).mockResolvedValue([{...submission,status:'published'}])
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    expect(await screen.findByRole('button',{name:'已加入公共库'})).toHaveProperty('disabled',true)
    expect(ragApi.submitPublic).not.toHaveBeenCalled()
  })

  it('shows the Checker queue and approves a pending submission',async()=>{
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    vi.mocked(ragApi.approvePublic).mockResolvedValue({...submission,status:'published',document_id:'shared-1',shared_document_id:'shared-1'})
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    await waitFor(()=>expect(screen.getByRole('button',{name:/^待审批/}).textContent).toContain('1'))
    expect(screen.getByRole('button',{name:'个人知识库'}).getAttribute('aria-current')).toBe('true')
    fireEvent.click(screen.getByRole('button',{name:/^待审批/}))
    await waitFor(()=>expect(ragApi.publicSubmissions).toHaveBeenCalled())
    expect(await screen.findByText('sanctions.pdf')).toBeTruthy()
    vi.mocked(ragApi.publicSubmissions).mockResolvedValue([])
    await act(async()=>{fireEvent.click(screen.getByRole('button',{name:'批准并发布'}))})
    expect(ragApi.approvePublic).toHaveBeenCalledWith('sub-1')
    await waitFor(()=>expect(screen.getByRole('button',{name:/^待审批/}).textContent).not.toContain('1'))
    fireEvent.click(screen.getByRole('button',{name:'刷新待审批'}))
    await waitFor(()=>expect(screen.getByRole('button',{name:/^待审批/}).textContent).not.toContain('1'))
  })

  it('does not treat an approval receipt for a different SHA as published',async()=>{
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    vi.mocked(ragApi.approvePublic).mockResolvedValue({...submission,status:'published',content_sha256:'b'.repeat(64),shared_document_id:'shared-1'})
    render(<KnowledgeLibrary inline open onClose={()=>{}}/> )
    fireEvent.click(screen.getByRole('button',{name:/^待审批/}))
    await waitFor(()=>expect(ragApi.publicSubmissions).toHaveBeenCalled())
    await act(async()=>{fireEvent.click(screen.getByRole('button',{name:'批准并发布'}))})
    expect(await screen.findByText('公共资料尚未完成入库或版本摘要不匹配，未发布')).toBeTruthy()
  })

  it('returns an application with a required reason',async()=>{
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    render(<KnowledgeLibrary inline open onClose={()=>{}}/> )
    fireEvent.click(screen.getByRole('button',{name:/^待审批/}))
    await waitFor(()=>expect(ragApi.publicSubmissions).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button',{name:'退回'}))
    const reason='请核对来源文件'
    fireEvent.change(screen.getByPlaceholderText('说明退回原因'),{target:{value:reason}})
    vi.mocked(ragApi.publicSubmissions).mockResolvedValue([])
    fireEvent.click(screen.getByRole('button',{name:'确认退回'}))
    await waitFor(()=>expect(ragApi.rejectPublic).toHaveBeenCalledWith('sub-1',reason))
    await waitFor(()=>expect(screen.getByRole('button',{name:/^待审批/}).textContent).not.toContain('1'))
  })

  it('lets a Checker apply using their own personal document',async()=>{
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    render(<KnowledgeLibrary inline open onClose={()=>{}}/>)
    await waitFor(()=>expect(ragApi.myPublicSubmissions).toHaveBeenCalled())
    fireEvent.click(screen.getByRole('button',{name:'详情'}))
    fireEvent.click(screen.getByRole('button',{name:'申请加入公共知识库'}))
    await waitFor(()=>expect(ragApi.submitPublic).toHaveBeenCalledWith('doc-1'))
  })

  it('uses public wording without changing shared API identifiers',async()=>{
    useAuthStore.getState().setAuth('test-token','reviewer','Checker',2)
    const {container}=render(<KnowledgeLibrary inline open sharedAvailable onClose={()=>{}} onQueryShared={()=>{}}/>)
    fireEvent.click(screen.getByRole('button',{name:'公共知识库'}))
    await waitFor(()=>expect(ragApi.publicDocuments).toHaveBeenCalled())
    expect(container.textContent).not.toContain('共享')
    expect(screen.getByRole('button',{name:'向助手查询公共资料'})).toBeTruthy()
  })
})
