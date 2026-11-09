import {act,fireEvent,render,screen,waitFor} from '@testing-library/react'
import {App,ConfigProvider} from 'antd'
import {expect,it,vi} from 'vitest'
import {CollaborationPanel} from '@/assistant/CollaborationPanel'
import {collaborationApi} from '@/assistant/collaboration'
import {useAuthStore} from '@/stores/auth'

vi.mock('@/assistant/collaboration',()=>({collaborationApi:{experts:vi.fn(),myProfile:vi.fn(),profile:vi.fn()}}))

it('protects pending profile edits, restores failed input, and closes only after success',async()=>{
  useAuthStore.setState({role:'reviewer'})
  vi.mocked(collaborationApi.experts).mockResolvedValue([])
  vi.mocked(collaborationApi.myProfile).mockResolvedValue({specialty:'贸易融资',bio:'旧介绍',tags:[]})
  let finish!:(value:unknown)=>void
  let fail!:(error:Error)=>void
  vi.mocked(collaborationApi.profile).mockImplementation(()=>new Promise((resolve,reject)=>{finish=resolve;fail=reject}))
  render(<ConfigProvider theme={{token:{motion:false}}}><App><CollaborationPanel inline open onClose={()=>{}} onChanged={async()=>{}} context="" showShowcase={false} session={undefined}/></App></ConfigProvider>)
  fireEvent.click(await screen.findByRole('button',{name:/我的资料/}))
  const bio=await screen.findByRole('textbox',{name:'个人介绍'}) as HTMLTextAreaElement
  fireEvent.change(bio,{target:{value:'第一次修改'}})
  const save=screen.getByRole('button',{name:'保存资料'})
  fireEvent.click(save)
  await waitFor(()=>expect(collaborationApi.profile).toHaveBeenCalledTimes(1))
  await waitFor(()=>expect(save.classList.contains('ant-btn-loading')).toBe(true))
  expect(bio.disabled).toBe(true)
  expect((screen.getByRole('textbox',{name:'专业方向'}) as HTMLInputElement).disabled).toBe(true)
  expect((screen.getByRole('button',{name:'贸易单据'}) as HTMLButtonElement).disabled).toBe(true)
  expect((screen.getByRole('button',{name:/取\s*消/}) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.queryByRole('button',{name:'Close'})).toBeNull()
  await act(async()=>{fail(new Error('资料暂时保存失败'))})
  await screen.findAllByText('资料暂时保存失败')
  expect(bio.disabled).toBe(false)
  expect(bio.value).toBe('第一次修改')
  fireEvent.change(bio,{target:{value:'修订后重试的介绍'}})
  fireEvent.click(screen.getByRole('button',{name:'保存资料'}))
  await waitFor(()=>expect(collaborationApi.profile).toHaveBeenCalledTimes(2))
  expect(bio.disabled).toBe(true)
  await act(async()=>{finish({saved:true})})
  expect(vi.mocked(collaborationApi.profile).mock.calls[0][0].bio).toBe('第一次修改')
  expect(vi.mocked(collaborationApi.profile).mock.calls[1][0].bio).toBe('修订后重试的介绍')
  await waitFor(()=>expect(screen.queryByRole('textbox',{name:'个人介绍'})).toBeNull())
})
