import {fireEvent,render,screen,waitFor} from '@testing-library/react'
import {App} from 'antd'
import {MemoryRouter,useLocation} from 'react-router-dom'
import {it,expect,vi} from 'vitest'
import AssistantView from '@/views/AssistantView'
const send=vi.fn()
vi.mock('@/assistant/useAssistant',()=>({useAssistant:()=>({loading:false,switching:false,sending:false,activeId:null,activeRun:null,taskCode:'',sessions:[],messages:[],membershipEvents:[],skills:[],tasks:[],capabilities:{configured:true,shared_rag_available:true},capabilitiesLoading:false,shared:false,error:'',notice:'',send,setError:vi.fn(),refreshCapabilities:vi.fn()})}))
vi.mock('@/assistant/KnowledgeLibrary',()=>({KnowledgeLibrary:({open,onClose}:{open:boolean,onClose:()=>void})=>open?<div>Existing library<button onClick={onClose}>Close library</button></div>:null,KnowledgeSource:()=>null}))
vi.mock('@/assistant/CollaborationPanel',()=>({CollaborationPanel:()=>null}))
vi.mock('@/assistant/SkillLibraryDrawer',()=>({SkillLibraryDrawer:()=>null}))
vi.mock('@/components/PdfSourceViewer',()=>({default:()=>null}))
vi.mock('@/assistant/KnowledgePdfPreview',()=>({KnowledgePdfPreview:()=>null}))
it('opens the existing library via URL and clears only its panel parameter without sending',async()=>{
 function Location(){return <output data-testid="url">{useLocation().search}</output>}
 render(<App><MemoryRouter initialEntries={['/assistant?panel=knowledge&keep=1']} future={{v7_startTransition:true,v7_relativeSplatPath:true}}><Location/><AssistantView/></MemoryRouter></App>)
 expect(screen.getByText('Existing library')).toBeTruthy()
 fireEvent.click(screen.getByRole('button',{name:'Close library'}))
 await waitFor(()=>expect(screen.queryByText('Existing library')).toBeNull())
 expect(screen.getByTestId('url').textContent).toBe('?keep=1')
 expect(send).not.toHaveBeenCalled()
})
