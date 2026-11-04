import {act,cleanup,render,screen} from '@testing-library/react'
import {afterEach,beforeEach,describe,expect,it,vi} from 'vitest'
import {KnowledgeSource} from '@/assistant/KnowledgeLibrary'
import {ragApi} from '@/assistant/ragApi'
// PDF pixels are checked in the real browser; this suite isolates source request lifecycle.
vi.mock('@/assistant/KnowledgePdfPreview',()=>({KnowledgePdfPreview:()=> <div title="知识库原件"/>}))
vi.mock('@/assistant/ragApi',async original=>({...await original<typeof import('@/assistant/ragApi')>(),ragApi:{readLocator:vi.fn(),sourceLocator:vi.fn()}}))
// Keep this lifecycle test independent of AntD animation/layout; existing UI tests cover its integration.
vi.mock('antd',async()=> {
 const React=await import('react')
 const components={
  Modal:({children,title}:any)=>React.createElement('div',{role:'dialog'},title,children),
  Alert:({message,action}:any)=>React.createElement('div',{role:'alert'},message,action),
  Button:({children,onClick}:any)=>React.createElement('button',{onClick},children),
  Empty:({description}:any)=>React.createElement('div',{},description),
  Drawer:()=>null,Input:{},List:{},Select:()=>null,Space:()=>null,Tag:()=>null,Timeline:()=>null,Upload:{},
 }
 return {...components,default:components}
})
const source={document_id:'fixture-doc',document_name:'fixture.pdf'}
const create=vi.fn(()=> 'blob:fixture'),revoke=vi.fn()
beforeEach(()=>{
 vi.resetAllMocks();vi.useFakeTimers()
 Object.defineProperty(URL,'createObjectURL',{configurable:true,value:create})
 Object.defineProperty(URL,'revokeObjectURL',{configurable:true,value:revoke})
 create.mockReturnValue('blob:fixture')
 vi.mocked(ragApi.readLocator).mockResolvedValue({pages:[{page:1,text:'真实返回文字'}]})
 vi.mocked(ragApi.sourceLocator).mockResolvedValue(new Blob(['pdf'],{type:'application/pdf'}))
})
afterEach(()=>{cleanup();vi.useRealTimers()})
async function flush(){await act(async()=>{})}
describe('knowledge source loading termination (isolated)',()=>{
 it('shows completed content independently while original hangs, then exposes timeout and retry',async()=>{
  vi.mocked(ragApi.sourceLocator).mockReturnValue(new Promise(()=>{}))
  render(<KnowledgeSource source={source} onClose={()=>{}}/>);await flush()
  expect(screen.getByText('真实返回文字')).toBeTruthy()
  expect(screen.getByText('正在读取原件…')).toBeTruthy()
  await act(async()=>{await vi.advanceTimersByTimeAsync(30000)})
  expect(screen.getByText(/原件读取超时/)).toBeTruthy()
  expect(screen.getByRole('button',{name:'重试读取原件'})).toBeTruthy()
  expect(screen.queryByText('正在读取原件…')).toBeNull()
  expect(vi.mocked(ragApi.sourceLocator).mock.calls[0][1]?.aborted).toBe(true)
 })
 it('renders original when content stalls, instead of gating both on allSettled',async()=>{
  vi.mocked(ragApi.readLocator).mockReturnValue(new Promise(()=>{}))
  render(<KnowledgeSource source={source} onClose={()=>{}}/>);await flush()
  expect(screen.getByTitle('知识库原件')).toBeTruthy()
  await act(async()=>{await vi.advanceTimersByTimeAsync(30000)})
  expect(screen.getByText(/解析内容读取超时/)).toBeTruthy()
  expect(screen.queryByText('正在读取解析内容…')).toBeNull()
 })
 it('ends loading when Blob URL creation throws, preserving text and an actionable error',async()=>{
  create.mockImplementation(()=>{throw new Error('Blob URL unavailable')})
  render(<KnowledgeSource source={source} onClose={()=>{}}/>);await flush()
  expect(screen.getByText('Blob URL unavailable')).toBeTruthy()
  expect(screen.getByText('真实返回文字')).toBeTruthy()
  expect(screen.queryByText('正在读取原件…')).toBeNull()
 })
 it('does not restart for equal locator objects, aborts on close and releases the Blob URL',async()=>{
  const view=render(<KnowledgeSource source={source} onClose={()=>{}}/>);await flush()
  view.rerender(<KnowledgeSource source={{...source}} onClose={()=>{}}/>);await flush()
  expect(ragApi.sourceLocator).toHaveBeenCalledTimes(1)
  const signal=vi.mocked(ragApi.sourceLocator).mock.calls[0][1]
  view.unmount()
  expect(signal?.aborted).toBe(true);expect(revoke).toHaveBeenCalledWith('blob:fixture')
 })
 it('shows unsupported preview guidance for a valid non-PDF, not a silent blank column',async()=>{
  vi.mocked(ragApi.sourceLocator).mockResolvedValue(new Blob(['text'],{type:'text/plain'}))
  render(<KnowledgeSource source={source} onClose={()=>{}}/>);await flush()
  expect(screen.getByText('此文件格式不支持直接预览，请下载原件查看。')).toBeTruthy()
  expect(screen.getByRole('link',{name:'下载原件'})).toBeTruthy()
 })
})
