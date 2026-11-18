import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import AssistantView from '@/views/AssistantView'
import { useAuthStore } from '@/stores/auth'

const controls = vi.hoisted(() => ({ send: vi.fn(), discuss: vi.fn(), prepare: vi.fn(), taskCode: '' }))
vi.mock('@/assistant/useAssistant', () => ({ useAssistant: () => ({
  loading: false, switching: false, sending: false, activeId: null, activeRun: null,
  taskCode: controls.taskCode, sessions: [], messages: [], membershipEvents: [], skills: [], tasks: [],
  capabilities: { configured: true, shared_rag_available: true }, capabilitiesLoading: false,
  shared: false, error: '', notice: '', skillId: undefined,
  setError: vi.fn(), setSkillId: vi.fn(), refreshCapabilities: vi.fn(), refreshSkills: vi.fn(),
  refreshSession: vi.fn(), selectSession: vi.fn(), deleteSession: vi.fn(), stop: vi.fn(),
  send: controls.send, discuss: controls.discuss, prepareWorkspace: controls.prepare,
  prepareCollaboration: controls.prepare, newConversation: vi.fn(),
}) }))
vi.mock('@/assistant/ragApi', async original => ({ ...await original<typeof import('@/assistant/ragApi')>(), ragApi: { documents: vi.fn().mockResolvedValue([]) } }))
vi.mock('@/assistant/CollaborationPanel', () => ({ CollaborationPanel: () => null }))
vi.mock('@/assistant/SkillLibraryDrawer', () => ({ SkillLibraryDrawer: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/assistant/KnowledgePdfPreview', () => ({ KnowledgePdfPreview: () => null }))

beforeEach(() => {
  vi.clearAllMocks()
  controls.taskCode = ''
  useAuthStore.getState().setAuth('test-only', 'operator', '经办人')
})
afterEach(cleanup)

it.each([false, true])('fills the existing shortcut without sending; workbench=%s', workbench => {
  controls.taskCode = workbench ? 'TASK-CURRENT' : ''
  render(<ConfigProvider theme={{ token: { motion: false } }}><App><MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <AssistantView workbench={workbench} taskCode={controls.taskCode} />
  </MemoryRouter></App></ConfigProvider>)
  expect(document.querySelectorAll('.hy-suggestions button')).toHaveLength(3)
  expect(screen.queryByRole('button', { name: /总结材料/ })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: /总结当前审核问题清单/ }))
  const input = screen.getByRole('textbox') as HTMLTextAreaElement
  expect(input.value).toContain('请总结当前关联任务的审核问题清单')
  expect(input.value).toContain('若没有关联任务，请先提示我关联审核任务或提供已存审核结果')
  expect(input.value).toContain('不同支付分别列出，独立问题不合并')
  expect(input.value).toContain('列出所有受影响规则编号、名称及审核项标识')
  expect(input.value).toContain('不触发重审、OCR、名单入库或其他写操作')
  expect(controls.send).not.toHaveBeenCalled()
  expect(controls.discuss).not.toHaveBeenCalled()
  expect(controls.prepare).not.toHaveBeenCalled()
  if (workbench) expect(screen.getByText('当前任务：TASK-CURRENT')).toBeTruthy()
  const draft = input.value
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }))
  expect(controls.send).toHaveBeenCalledTimes(1)
  const sent = controls.send.mock.calls[0][0] as string
  if (workbench) {
    const [question, context] = sent.split('\n\n[慧眼咨询上下文 v1]\n')
    expect(question).toBe(draft)
    expect(JSON.parse(context).userText).toBe(draft)
    expect(JSON.parse(context).instructions).toContain('本轮为只读咨询，不修改业务数据或流程。')
  } else expect(sent).toBe(draft)
})
