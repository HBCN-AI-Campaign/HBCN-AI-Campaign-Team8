import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { beforeEach, expect, it, vi } from 'vitest'
import { SkillPublicationPanel } from '@/assistant/SkillPublicationPanel'
import { SkillPanel } from '@/assistant/SkillPanel'
import { collaborationApi, type SkillPublication } from '@/assistant/collaboration'
import { useAuthStore } from '@/stores/auth'

vi.mock('@/assistant/collaboration', () => ({ collaborationApi: {
  skillPublications: vi.fn(), reviewSkillPublication: vi.fn(), submitSkillPublication: vi.fn(),
  library: vi.fn(), skill: vi.fn(),
} }))
const item: SkillPublication = { id:'request-1',skill_id:'private-1-method',revision:3,content_sha256:'a'.repeat(64),
  name:'材料方法',desc:'先看原件',instructions:'冻结的第三版正文',status:'pending',submitter_name:'经办同事',
  reviewer_name:null,review_reason:'',public_skill_id:null,created_at:'2026-11-18T08:00:00Z',decided_at:null,can_review:true }
beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ role:'reviewer', userId:2 })
  vi.mocked(collaborationApi.skillPublications).mockResolvedValue({items:[item],pending_count:1,can_review:true})
  vi.mocked(collaborationApi.reviewSkillPublication).mockResolvedValue({...item,status:'approved',public_skill_id:'public-skill-1'})
})
function wrap(children: React.ReactNode) {
  return render(<ConfigProvider theme={{token:{motion:false}}}><App>{children}</App></ConfigProvider>)
}
async function openRecord() {
  fireEvent.click(await screen.findByRole('button',{name:'技能审批（待审 1）'}))
  fireEvent.click(await screen.findByText(/材料方法 · 第3版/))
  return screen.findByLabelText('发布申请：request-1')
}
it('shows a persisted pending count and frozen instructions/hash, then refreshes after approval', async () => {
  const onChanged=vi.fn().mockResolvedValue(undefined)
  wrap(<SkillPublicationPanel revision={0} onChanged={onChanged}/>)
  const record=await openRecord()
  expect(within(record).getByText(item.instructions)).toBeTruthy()
  expect(within(record).getByText(/SHA256/).textContent).toContain(item.content_sha256)
  vi.mocked(collaborationApi.skillPublications).mockResolvedValue({items:[{...item,status:'approved',reviewer_name:'Checker',public_skill_id:'public-skill-1'}],pending_count:0,can_review:true})
  fireEvent.click(within(record).getByRole('button',{name:'批准发布'}))
  await waitFor(()=>expect(collaborationApi.reviewSkillPublication).toHaveBeenCalledWith(item.id,'approved',''))
  await screen.findByRole('button',{name:'技能审批（待审 0）'})
  expect(onChanged).toHaveBeenCalledTimes(1)
})
it('requires a rejection reason and preserves it after an API failure for retry', async () => {
  vi.mocked(collaborationApi.reviewSkillPublication).mockRejectedValueOnce(new Error('审批暂不可用'))
  wrap(<SkillPublicationPanel revision={0} onChanged={async()=>{}}/>)
  const record=await openRecord()
  fireEvent.click(within(record).getByRole('button',{name:'退回申请'}))
  await screen.findByText('请填写退回原因')
  expect(collaborationApi.reviewSkillPublication).not.toHaveBeenCalled()
  fireEvent.change(within(record).getByRole('textbox'),{target:{value:'补充引用来源'}})
  fireEvent.click(within(record).getByRole('button',{name:'退回申请'}))
  await screen.findByText('审批暂不可用')
  expect((within(record).getByRole('textbox') as HTMLTextAreaElement).value).toBe('补充引用来源')
  fireEvent.click(within(record).getByRole('button',{name:'退回申请'}))
  await waitFor(()=>expect(collaborationApi.reviewSkillPublication).toHaveBeenCalledTimes(2))
  expect(collaborationApi.reviewSkillPublication).toHaveBeenLastCalledWith(item.id,'rejected','补充引用来源')
})
it('does not offer review actions for the current checker own submission', async () => {
  vi.mocked(collaborationApi.skillPublications).mockResolvedValue({items:[{...item,can_review:false}],pending_count:0,can_review:true})
  wrap(<SkillPublicationPanel revision={0} onChanged={async()=>{}}/>)
  fireEvent.click(await screen.findByRole('button',{name:'技能审批（待审 0）'}))
  fireEvent.click(await screen.findByText(/材料方法 · 第3版/))
  expect(screen.queryByRole('button',{name:'批准发布'})).toBeNull()
  expect(screen.queryByRole('button',{name:'退回申请'})).toBeNull()
  expect(await screen.findByText(/申请人不能审批自己的申请/)).toBeTruthy()
})
it('clears the previous checker unsent rejection draft when the account changes', async () => {
  wrap(<SkillPublicationPanel revision={0} onChanged={async()=>{}}/>)
  const record=await openRecord()
  fireEvent.change(within(record).getByRole('textbox'),{target:{value:'前一账号的草稿'}})
  act(()=>useAuthStore.setState({userId:3}))
  const reopened=await openRecord()
  expect((within(reopened).getByRole('textbox') as HTMLTextAreaElement).value).toBe('')
})
it('shows the applicant rejection explanation after reopening without exposing review actions', async () => {
  useAuthStore.setState({role:'operator',userId:1})
  vi.mocked(collaborationApi.skillPublications).mockResolvedValue({items:[{...item,status:'rejected',can_review:false,review_reason:'请说明来源',reviewer_name:'Checker'}],pending_count:0,can_review:false})
  wrap(<SkillPublicationPanel revision={0} onChanged={async()=>{}}/>)
  fireEvent.click(await screen.findByRole('button',{name:'我的发布申请（待审 0）'}))
  fireEvent.click(await screen.findByText(/材料方法 · 第3版/))
  expect(await screen.findByText('审批说明：请说明来源')).toBeTruthy()
  expect(screen.queryByRole('button',{name:'批准发布'})).toBeNull()
})
it('submits the displayed personal revision without changing the personal skill', async () => {
  useAuthStore.setState({role:'operator',userId:1})
  const skill={id:item.skill_id,name:item.name,desc:item.desc,instructions:'个人新稿',version:'1.0.3',owner:'本人',license:'Internal',permissions:[],editable:true,revision:3}
  vi.mocked(collaborationApi.library).mockResolvedValue([{...skill,source:'个人',installed:false,update_available:false}])
  vi.mocked(collaborationApi.skill).mockResolvedValue(skill)
  vi.mocked(collaborationApi.submitSkillPublication).mockResolvedValue(item)
  wrap(<SkillPanel open disabled={false} onClose={()=>{}} onSelect={()=>{}} onChanged={async()=>{}}/>)
  fireEvent.click(await screen.findByText('材料方法'))
  fireEvent.click(await screen.findByRole('button',{name:'申请发布到公共技能库'}))
  await waitFor(()=>expect(collaborationApi.submitSkillPublication).toHaveBeenCalledWith(item.skill_id,3))
  expect(skill.instructions).toBe('个人新稿')
})
