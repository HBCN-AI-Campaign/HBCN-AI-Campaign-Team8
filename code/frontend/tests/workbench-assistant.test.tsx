import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import WorkbenchAssistant from '@/views/task-object/WorkbenchAssistant'
import { ragApi } from '@/assistant/ragApi'
import { useAuthStore } from '@/stores/auth'

const controls = vi.hoisted(() => ({ send: vi.fn(), discuss: vi.fn(), prepare: vi.fn(), newConversation: vi.fn() }))
vi.mock('@/assistant/useAssistant', () => ({ useAssistant: () => ({
  loading: false, switching: false, sending: false, activeId: null, activeRun: null,
  taskCode: 'TASK-1', sessions: [], messages: [], membershipEvents: [], skills: [], tasks: [],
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
  fireEvent.click(await screen.findByRole('tab', { name: '共享知识库' }))
  expect(screen.getByText('团队共享资料')).toBeTruthy()
  view.rerender(content(true))
  expect(screen.getByRole('tab', { name: '共享知识库' }).getAttribute('aria-selected')).toBe('true')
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
