import {act,fireEvent,render,screen,waitFor,within} from '@testing-library/react'
import {App,ConfigProvider} from 'antd'
import {expect,it,vi} from 'vitest'
import {SkillPanel} from '@/assistant/SkillPanel'
import {collaborationApi,type LibrarySkill,type SkillDetail} from '@/assistant/collaboration'

vi.mock('@/assistant/collaboration',()=>({collaborationApi:{skillPublications:vi.fn(),library:vi.fn(),skill:vi.fn(),exportSkill:vi.fn()}}))

it('keeps a late skill export attached to the skill it belongs to',async()=>{
  vi.mocked(collaborationApi.skillPublications).mockResolvedValue({items:[],pending_count:0,can_review:false})
  const first:SkillDetail={id:'mine-a',name:'金额核对',desc:'金额技能',instructions:'金额核对指引',version:'1',owner:'本人',license:'Internal',permissions:[],editable:true,revision:1}
  const second:SkillDetail={...first,id:'mine-b',name:'币种核对',desc:'币种技能',instructions:'币种核对指引'}
  const catalog:LibrarySkill[]=[first,second].map(item=>({...item,source:'本人维护',installed:true,update_available:false}))
  vi.mocked(collaborationApi.library).mockResolvedValue(catalog)
  vi.mocked(collaborationApi.skill).mockImplementation(async id=>id===first.id?first:second)
  let finish!:(value:{filename:string,content:string})=>void
  vi.mocked(collaborationApi.exportSkill).mockImplementation(()=>new Promise(resolve=>{finish=resolve}))
  render(<ConfigProvider theme={{token:{motion:false}}}><App><SkillPanel inline open onClose={()=>{}} onSelect={()=>{}} onChanged={async()=>{}} disabled={false}/></App></ConfigProvider>)
  fireEvent.click(await screen.findByText(first.name))
  await screen.findByText(first.instructions)
  fireEvent.click(screen.getByRole('button',{name:'导出 SKILL.md'}))
  await waitFor(()=>expect(collaborationApi.exportSkill).toHaveBeenCalledWith(first.id))
  // Switching an expanded row remains possible while the export is pending.
  fireEvent.click(screen.getByText(second.name))
  await screen.findByText(second.instructions)
  await act(async()=>{finish({filename:'SKILL.md',content:'ONLY-FIRST-SKILL-EXPORT'})})
  const detail=screen.getByLabelText('详情：'+second.name)
  expect(within(detail).queryByText('ONLY-FIRST-SKILL-EXPORT')).toBeNull()
  expect(within(detail).queryByRole('button',{name:'下载 SKILL.md'})).toBeNull()
  // A regular export still displays under its own currently expanded skill.
  fireEvent.click(within(detail).getByRole('button',{name:'导出 SKILL.md'}))
  await waitFor(()=>expect(collaborationApi.exportSkill).toHaveBeenLastCalledWith(second.id))
  await act(async()=>{finish({filename:'SKILL.md',content:'ONLY-SECOND-SKILL-EXPORT'})})
  expect(await within(detail).findByText('ONLY-SECOND-SKILL-EXPORT')).toBeTruthy()
  expect(within(detail).getByRole('button',{name:'下载 SKILL.md'})).toBeTruthy()
})
