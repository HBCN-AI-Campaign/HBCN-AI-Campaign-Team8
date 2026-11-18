import {act,fireEvent,render,screen,waitFor} from '@testing-library/react'
import {App,ConfigProvider} from 'antd'
import {beforeEach,expect,it,vi} from 'vitest'
import {SkillPanel} from '@/assistant/SkillPanel'
import {collaborationApi,type LibrarySkill,type SkillDetail} from '@/assistant/collaboration'

vi.mock('@/assistant/collaboration',()=>({collaborationApi:{skillPublications:vi.fn(),library:vi.fn(),skill:vi.fn(),exportSkill:vi.fn()}}))

const skill:SkillDetail={id:'personal-amount',name:'金额核对',desc:'核对金额字段',instructions:'先读金额，再核对币种及单位。',version:'1',owner:'本人',license:'Internal',permissions:[],editable:true,revision:1}
const row:LibrarySkill={...skill,source:'本人维护',installed:true,update_available:false}
beforeEach(()=>{vi.resetAllMocks();vi.mocked(collaborationApi.skillPublications).mockResolvedValue({items:[],pending_count:0,can_review:false})})
function mount(){
  return render(<ConfigProvider theme={{token:{motion:false}}}><App><SkillPanel inline open disabled={false} onClose={()=>{}} onSelect={()=>{}} onChanged={async()=>{}}/></App></ConfigProvider>)
}

it.each(['success','failure'])('reloads the expanded skill after its detail failed: %s',async(outcome)=>{
  vi.mocked(collaborationApi.library).mockResolvedValue([row])
  vi.mocked(collaborationApi.skill).mockRejectedValueOnce(new Error('技能详情暂时不可用'))
  if(outcome==='success') vi.mocked(collaborationApi.skill).mockResolvedValueOnce(skill)
  else vi.mocked(collaborationApi.skill).mockRejectedValueOnce(new Error('详情仍不可用，请稍后重试'))
  mount()
  fireEvent.click(await screen.findByText(skill.name))
  await screen.findAllByText('技能详情暂时不可用')
  expect(collaborationApi.skill).toHaveBeenCalledTimes(1)
  fireEvent.click(screen.getByRole('button',{name:'重新加载'}))
  await waitFor(()=>expect(collaborationApi.skill).toHaveBeenCalledTimes(2))
  if(outcome==='success') expect(await screen.findByText(skill.instructions)).toBeTruthy()
  else {
    await screen.findAllByText('详情仍不可用，请稍后重试')
    expect(screen.queryByText(skill.instructions)).toBeNull()
    expect(screen.getByRole('button',{name:'重新加载'})).toBeTruthy()
  }
  expect(screen.queryAllByText('技能详情暂时不可用')).toHaveLength(0)
})

it('ignores old detail failures on scope switches while preserving an active mutation',async()=>{
  vi.mocked(collaborationApi.library).mockResolvedValue([row])
  let fail!:(error:Error)=>void
  vi.mocked(collaborationApi.skill).mockImplementation(()=>new Promise((_resolve,reject)=>{fail=reject}))
  mount()
  fireEvent.click(await screen.findByText(skill.name))
  await waitFor(()=>expect(collaborationApi.skill).toHaveBeenCalledTimes(1))
  fireEvent.click(screen.getByText('公共技能库'))
  await act(async()=>{fail(new Error('上一范围的详情失败'))})
  expect(screen.queryAllByText('上一范围的详情失败')).toHaveLength(0)
  expect(screen.queryByRole('button',{name:'重新加载'})).toBeNull()
  expect(collaborationApi.skill).toHaveBeenCalledTimes(1)
  expect((screen.getByRole('button',{name:'新建技能'}) as HTMLButtonElement).disabled).toBe(false)
  vi.mocked(collaborationApi.skill).mockResolvedValue(skill)
  let finish!:(value:{filename:string,content:string})=>void
  vi.mocked(collaborationApi.exportSkill).mockImplementation(()=>new Promise(resolve=>{finish=resolve}))
  fireEvent.click(screen.getByText('我的技能'))
  fireEvent.click(await screen.findByText(skill.name))
  await screen.findByText(skill.instructions)
  fireEvent.click(screen.getByRole('button',{name:'导出 SKILL.md'}))
  await waitFor(()=>expect(collaborationApi.exportSkill).toHaveBeenCalledTimes(1))
  fireEvent.click(screen.getByText('公共技能库'))
  expect((screen.getByRole('button',{name:'新建技能'}) as HTMLButtonElement).disabled).toBe(true)
  await act(async()=>{finish({filename:'SKILL.md',content:'Valid source skill'})})
  await waitFor(()=>expect((screen.getByRole('button',{name:'新建技能'}) as HTMLButtonElement).disabled).toBe(false))
})
