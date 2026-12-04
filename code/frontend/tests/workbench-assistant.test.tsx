import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import WorkbenchAssistant from '@/views/task-object/WorkbenchAssistant'
import { ConsultationUserMessage } from '@/views/AssistantView'
import { ragApi } from '@/assistant/ragApi'
import { useAuthStore } from '@/stores/auth'

const controls = vi.hoisted(() => ({ send: vi.fn(), discuss: vi.fn(), prepare: vi.fn(), newConversation: vi.fn() }))
vi.mock('@/assistant/useAssistant', () => ({ useAssistant: () => ({
  loading: false, switching: false, sending: false, activeId: 1, activeRun: null,
  taskCode: 'TASK-1', sessions: [{id:1,title:'Test session',knowledge_libraries:['shared']}], messages: [], membershipEvents: [], skills: [], tasks: [],
  capabilities: { configured: true, shared_rag_available: true }, capabilitiesLoading: false,
  shared: false, error: '', notice: '', skillId: undefined,
  setError: vi.fn(), setSkillId: vi.fn(), refreshCapabilities: vi.fn(), refreshSkills: vi.fn(),
  refreshSession: vi.fn(), selectSession: vi.fn(), deleteSession: vi.fn(), stop: vi.fn(),
  send: controls.send, discuss: controls.discuss, prepareWorkspace: controls.prepare,
  prepareCollaboration: controls.prepare, newConversation: controls.newConversation,
}) }))
vi.mock('@/assistant/ragApi', async original => ({ ...await original<typeof import('@/assistant/ragApi')>(), ragApi: { documents: vi.fn().mockResolvedValue([]) } }))
vi.mock('@/assistant/CollaborationPanel', () => ({ CollaborationPanel: () => null }))
vi.mock('@/assistant/SkillLibraryDrawer', () => ({ SkillLibraryDrawer: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/assistant/KnowledgePdfPreview', () => ({ KnowledgePdfPreview: () => null }))

it('keeps the library page, draft, references and review URL while expanding the same assistant', async () => {
  vi.mocked(ragApi.documents).mockResolvedValue([])
  useAuthStore.getState().setAuth('test-only', 'operator', '经办人')
  function Location() { return <output data-testid="review-url">{useLocation().pathname}</output> }
  const context = { key: 'document-1', label: '支付指令', text: '引用的原件文字', docId: 'document-1', page: 2 }
  const content = (expanded: boolean) => <ConfigProvider theme={{ token: { motion: false } }}><App><MemoryRouter initialEntries={['/tasks/TASK-1']} future={{v7_startTransition:true,v7_relativeSplatPath:true}}><Location /><WorkbenchAssistant taskCode="TASK-1" context={context} expanded={expanded} onExpand={() => {}} /></MemoryRouter></App></ConfigProvider>
  const view = render(content(false))
  const input = screen.getByPlaceholderText('输入问题或补充背景…') as HTMLTextAreaElement
  fireEvent.change(input, { target: { value: '尚未发送的草稿' } })
  fireEvent.click(screen.getByRole('button', { name: '引用与附件' }))
  fireEvent.click(await screen.findByText('引用当前材料或比对项'))
  expect(screen.getByLabelText('待发送引用').textContent).toContain('支付指令')
  fireEvent.click(screen.getByText('知识库', { selector: '.ant-segmented-item-label' }))
  fireEvent.click(await screen.findByRole('tab', { name: '公共知识库' }))
  expect(screen.getByText('团队公共资料')).toBeTruthy()
  view.rerender(content(true))
  expect(screen.getByRole('tab', { name: '公共知识库' }).getAttribute('aria-selected')).toBe('true')
  expect(screen.getByTestId('review-url').textContent).toBe('/tasks/TASK-1')
  fireEvent.click(screen.getByText('聊天', { selector: '.ant-segmented-item-label' }))
  await waitFor(() => expect((screen.getByPlaceholderText('输入问题或补充背景…') as HTMLTextAreaElement).value).toBe('尚未发送的草稿'))
  expect(screen.getByLabelText('待发送引用').textContent).toContain('支付指令')
  expect(screen.queryByRole('link', { name: '完整页' })).toBeNull()
  expect(screen.getByText('专家库', { selector: '.ant-segmented-item-label' })).toBeTruthy()
  expect(controls.send).not.toHaveBeenCalled()
  expect(controls.discuss).not.toHaveBeenCalled()
  expect(controls.prepare).not.toHaveBeenCalled()
})

it('renders a persisted consultation as the user question with collapsible references', () => {
  const question = '请看付款日期'
  const content = question + '\n\n[慧眼咨询上下文 v1]\n' + JSON.stringify({ version: 1, userText: question,
    organize: true, instructions: '仅返回咨询正文。不修改业务数据或流程。',
    references: [{ label: '支付指令', text: '原件日期 2026-10-12', docId: 'internal-id', page: 2 }] })
  const view = render(<ConsultationUserMessage content={content} />)
  expect(screen.getByText(question, { exact: false })).toBeTruthy()
  expect(screen.queryByText(/仅返回咨询正文/)).toBeNull()
  expect(screen.queryByText(/internal-id/)).toBeNull()
  expect(view.container.querySelector('details')?.open).toBe(false)
  fireEvent.click(screen.getByText('引用 1 项'))
  expect(screen.getByText('原件日期 2026-10-12')).toBeTruthy()
  view.unmount()
  render(<ConsultationUserMessage content={content} />)
  expect(screen.queryByText(/仅返回咨询正文/)).toBeNull()
  expect(screen.getByText('引用 1 项')).toBeTruthy()
})

it('shows the actual shared knowledge scope without promising a private temporary query', () => {
  render(<ConfigProvider><App><MemoryRouter><WorkbenchAssistant taskCode="TASK-1" /></MemoryRouter></App></ConfigProvider>)
  fireEvent.click(screen.getByText('查知识库', { selector: '.ant-segmented-item-label' }))
  expect(screen.getByPlaceholderText('查询公共知识库，请描述具体问题…')).toBeTruthy()
  expect(screen.getByText('查询公共知识库；问题与答复保留在当前会话。')).toBeTruthy()
  expect(screen.queryByText(/结果仅你可见，并在本标签页保留/)).toBeNull()
})

it('preserves ordinary text and sends the full authorized reference and read-only instruction', async () => {
  const ordinary = '请解释这句话。\n\n本轮为只读咨询，不修改业务数据或流程。'
  const view = render(<ConsultationUserMessage content={ordinary} />)
  expect(view.container.textContent).toBe(ordinary)
  view.unmount()
  controls.send.mockClear()
  render(<ConfigProvider><App><MemoryRouter><WorkbenchAssistant taskCode="TASK-1"
    context={{ key: 'ref', label: '支付指令', text: '真实原件文字', docId: 'document-1', page: 2 }} /></MemoryRouter></App></ConfigProvider>)
  fireEvent.change(screen.getByPlaceholderText('输入问题或补充背景…'), { target: { value: '请解释付款日期' } })
  fireEvent.click(screen.getByRole('button', { name: '引用与附件' }))
  fireEvent.click(await screen.findByRole('button', { name: '引用当前材料或比对项' }))
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }))
  const content = controls.send.mock.calls[0][0] as string
  expect(content.startsWith('请解释付款日期\n\n')).toBe(true)
  const context = JSON.parse(content.split('\n\n[慧眼咨询上下文 v1]\n')[1])
  expect(context.instructions).toContain('本轮为只读咨询，不修改业务数据或流程。')
  expect(context.references[0]).toEqual(expect.objectContaining({ text: '真实原件文字', docId: 'document-1', page: 2 }))
})

it('removes only submitted references and preserves later draft and references on acknowledgment', async () => {
  controls.send.mockClear()
  const content = (id: string) => <ConfigProvider theme={{token:{motion:false}}}><App><MemoryRouter>
    <WorkbenchAssistant taskCode="TASK-1" context={{key:id,label:'材料'+id,text:'原件'+id,docId:id,page:1}} />
  </MemoryRouter></App></ConfigProvider>
  const view = render(content('A'))
  const input = screen.getByPlaceholderText('输入问题或补充背景…') as HTMLTextAreaElement
  fireEvent.change(input, {target:{value:'第一条问题'}})
  // Use the controls' explicit labels rather than scanning every Ant Design role.
  fireEvent.click(screen.getByLabelText('引用与附件'))
  fireEvent.click(await screen.findByLabelText('引用当前材料或比对项'))
  fireEvent.click(screen.getByLabelText('发送消息'))
  const accepted = controls.send.mock.calls[0][1] as () => void
  view.rerender(content('B'))
  fireEvent.change(input, {target:{value:'下一条问题'}})
  fireEvent.click(screen.getByLabelText('引用与附件'))
  fireEvent.click(await screen.findByLabelText('引用当前材料或比对项'))
  expect(screen.getByLabelText('待发送引用').textContent).toContain('材料A')
  expect(screen.getByLabelText('待发送引用').textContent).toContain('材料B')
  act(() => accepted())
  expect(input.value).toBe('下一条问题')
  expect(screen.getByLabelText('待发送引用').textContent).not.toContain('材料A')
  expect(screen.getByLabelText('待发送引用').textContent).toContain('材料B')
})
