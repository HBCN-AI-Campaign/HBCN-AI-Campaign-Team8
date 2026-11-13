import {useState} from 'react'
import {App,ConfigProvider} from 'antd'
import {fireEvent,render,screen,waitFor} from '@testing-library/react'
import {beforeEach,afterEach,expect,it,vi} from 'vitest'
import {ConversationFiles} from '@/assistant/ConversationFiles'
import {useAuthStore} from '@/stores/auth'

const fetcher=vi.fn()
beforeEach(()=>{vi.stubGlobal('fetch',fetcher);fetcher.mockReset();useAuthStore.setState({token:'file-test-token',role:'reviewer'})})
afterEach(()=>vi.unstubAllGlobals())
const wrap=(element:React.ReactNode)=>render(<ConfigProvider theme={{token:{motion:false}}}><App>{element}</App></ConfigProvider>)

it('creates a room for an office upload and sends actual multipart content',async()=>{
  let uploaded=false
  fetcher.mockImplementation(async(_url:string,options?:RequestInit)=>{
    if(options?.method==='POST'){uploaded=true;return Response.json({id:'file-1'})}
    return Response.json(uploaded?[{id:'file-1',name:'模板.xlsx',kind:'input',size:100}]:[])
  })
  const ensure=vi.fn(async()=>7)
  function Office(){const[id,setId]=useState<number|null>(null);const[uploading,setUploading]=useState(false);return <ConversationFiles sessionId={id} disabled={false} revision="0" uploading={uploading} onUploading={(_id,value)=>setUploading(value)} ensureSession={async()=>{const value=await ensure();setId(value);return value}}/>}
  const view=wrap(<Office/>)
  const file=new File(['real file bytes'],'模板.xlsx')
  fireEvent.change(view.container.querySelector('input[type="file"]')!,{target:{files:[file]}})
  expect(await screen.findByText('模板.xlsx')).toBeTruthy()
  expect(ensure).toHaveBeenCalledTimes(1)
  const call=fetcher.mock.calls.find(([,options])=>options?.method==='POST')!
  expect(call[0]).toContain('/sessions/7/files')
  expect(call[1].headers.Authorization).toBe('Bearer file-test-token')
  expect((call[1].body as FormData).get('file')).toBe(file)
})

it('shows actual outputs, missing fields and provenance rather than a fabricated download',async()=>{
  fetcher.mockResolvedValue(Response.json([{id:'output-1',name:'成品.xlsx',kind:'output',size:500,
    receipt:{written:[{sheet:'贷款信息',cell:'B2',value:'真实字段值',source:'task.borrower'}],errors:[],missing:['贷款到期日'],formula_note:'公式保留，打开时重算'}}]))
  wrap(<ConversationFiles sessionId={7} disabled={false} revision="done" uploading={false} onUploading={vi.fn()} ensureSession={vi.fn()}/>)
  expect(await screen.findByText('成品.xlsx')).toBeTruthy()
  expect(screen.getByText(/待补充：贷款到期日/)).toBeTruthy()
  expect(screen.getByText('任务资料 · 借款人')).toBeTruthy()
  expect(screen.queryByText('task.borrower')).toBeNull()
  expect(screen.getByText('真实字段值')).toBeTruthy()
})

it('keeps business provenance descriptions and replaces unknown internal fields with a business source',async()=>{
  fetcher.mockResolvedValue(Response.json([{id:'output-2',name:'填写结果.xlsx',kind:'output',size:500,
    receipt:{written:[
      {sheet:'信息',cell:'B2',value:'A',source:'task.internal_version'},
      {sheet:'信息',cell:'B3',value:'B',source:'付款指令第2页'},
      {sheet:'信息',cell:'B4',value:'C',source:'internal_field'},
    ],errors:[],missing:[],formula_note:''}}]))
  wrap(<ConversationFiles sessionId={7} disabled={false} revision="done" uploading={false} onUploading={vi.fn()} ensureSession={vi.fn()}/>)
  expect(await screen.findByText('填写结果.xlsx')).toBeTruthy()
  expect(screen.getByText('任务资料')).toBeTruthy()
  expect(screen.getByText('付款指令第2页')).toBeTruthy()
  expect(screen.getByText('业务资料')).toBeTruthy()
  expect(screen.queryByText('task.internal_version')).toBeNull()
  expect(screen.queryByText('internal_field')).toBeNull()
})

it('shows file API failure and allows reloading without inventing files',async()=>{
  fetcher.mockResolvedValueOnce(Response.json({detail:'已无权访问此会话'},{status:404})).mockResolvedValueOnce(Response.json([]))
  wrap(<ConversationFiles sessionId={7} disabled={false} revision="0" uploading={false} onUploading={vi.fn()} ensureSession={vi.fn()}/>)
  expect(await screen.findByText('已无权访问此会话')).toBeTruthy()
  fireEvent.click(screen.getByText('重新加载'))
  await waitFor(()=>expect(screen.queryByText('已无权访问此会话')).toBeNull())
  expect(screen.queryByText('生成文件')).toBeNull()
})
