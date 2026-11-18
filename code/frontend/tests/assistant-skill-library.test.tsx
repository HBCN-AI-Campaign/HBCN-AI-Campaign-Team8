import {App,ConfigProvider} from 'antd'
import {fireEvent,render,screen,waitFor} from '@testing-library/react'
import {beforeEach,expect,it,vi} from 'vitest'
import {SkillLibraryDrawer} from '@/assistant/SkillLibraryDrawer'
import {collaborationApi} from '@/assistant/collaboration'
import type {LibrarySkill} from '@/assistant/collaboration'

vi.mock('@/assistant/collaboration',async original=>{
 const actual=await original<typeof import('@/assistant/collaboration')>()
 return {...actual,collaborationApi:{...actual.collaborationApi,skillPublications:vi.fn(),library:vi.fn(),skill:vi.fn(),installSkill:vi.fn(),createSkill:vi.fn()}}
})
const office:LibrarySkill={id:'term-explain',name:'术语解释',desc:'结合上下文解释缩写',version:'1.0',owner:'项目',license:'Internal',permissions:[],source:'project',category:'office',order:10,installed:false,update_available:false,editable:false}
const review:LibrarySkill={...office,id:'review',name:'授信材料核对',desc:'对照授信条件',category:'review',order:1000}
const own={...office,id:'personal',name:'个人指引',desc:'我的方法',editable:true,revision:1,instructions:'已有指引'}

beforeEach(()=>{
 vi.resetAllMocks()
 vi.mocked(collaborationApi.skillPublications).mockResolvedValue({items:[],pending_count:0,can_review:false})
 vi.mocked(collaborationApi.library).mockResolvedValue([review,office,own])
 vi.mocked(collaborationApi.skill).mockResolvedValue(own)
})
function mount(){
 const choose=vi.fn(),refresh=vi.fn().mockResolvedValue([office,review,own])
 render(<ConfigProvider theme={{token:{motion:false}}}><App><SkillLibraryDrawer open disabled={false} onClose={vi.fn()} onChoose={choose} onRefreshSkills={refresh}/></App></ConfigProvider>)
 return {choose,refresh}
}
it('lists office skills first and selects an unbookmarked skill without installing it',async()=>{
 const {choose}=mount()
 fireEvent.click(screen.getByText('公共技能库'))
 await screen.findByText('术语解释')
 const titles=Array.from(document.querySelectorAll('.hy-skill-row strong')).map(node=>node.textContent)
 expect(titles.indexOf('术语解释')).toBeLessThan(titles.indexOf('授信材料核对'))
 fireEvent.click(screen.getByRole('button',{name:'选用 术语解释'}))
 expect(choose).toHaveBeenCalledWith(expect.objectContaining({id:office.id}))
 expect(collaborationApi.installSkill).not.toHaveBeenCalled()
})
it('searches the compact catalog without opening a second detail dialog',async()=>{
 mount();fireEvent.click(screen.getByText('公共技能库'));await screen.findByText('术语解释')
 fireEvent.change(screen.getByRole('searchbox',{name:'搜索技能'}),{target:{value:'授信'}})
 expect(screen.getByText('授信材料核对')).toBeTruthy()
 expect(screen.queryByText('术语解释')).toBeNull()
 fireEvent.change(screen.getByRole('searchbox',{name:'搜索技能'}),{target:{value:''}})
 fireEvent.click(screen.getByText('我的技能'))
 fireEvent.click(screen.getByText('个人指引'))
 expect(await screen.findByText('已有指引')).toBeTruthy()
 expect(screen.queryByRole('dialog',{name:'个人指引'})).toBeNull()
})
it('protects a changed personal instruction when canceling the editor',async()=>{
 mount();fireEvent.click(await screen.findByText('个人指引'))
 fireEvent.click(await screen.findByRole('button',{name:/编辑/}))
 fireEvent.change(screen.getByLabelText('执行指引'),{target:{value:'尚未保存的指引'}})
 fireEvent.click(screen.getByRole('button',{name:/^取\s*消$/}))
 await screen.findAllByText('放弃未保存的技能修改？')
 fireEvent.click(screen.getByRole('button',{name:'继续编辑'}))
 expect((screen.getByLabelText('执行指引') as HTMLTextAreaElement).value).toBe('尚未保存的指引')
 expect(collaborationApi.createSkill).not.toHaveBeenCalled()
})
