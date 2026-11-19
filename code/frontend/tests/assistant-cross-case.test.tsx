import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import WorkbenchAssistant from '@/views/task-object/WorkbenchAssistant'
import { ConsultationUserMessage } from '@/views/AssistantView'
import { ragApi } from '@/assistant/ragApi'
import { useAuthStore } from '@/stores/auth'

const controls = vi.hoisted(() => ({ send: vi.fn(), discuss: vi.fn(), prepare: vi.fn(), newConversation: vi.fn(), setTaskCode: vi.fn() }))
vi.mock('@/assistant/useAssistant', () => ({ useAssistant: () => ({
  loading: false, switching: false, sending: false, activeId: null, activeRun: null,
  taskCode: 'TASK-1', sessions: [{id:1,title:'First history',task_code:'TASK-1'},{id:2,title:'Other history',task_code:'TASK-2'}], messages: [], membershipEvents: [], skills: [], tasks: [{task_code:'TASK-1',borrower:'One'},{task_code:'TASK-2',borrower:'Two'}],
  capabilities: { configured: true, shared_rag_available: true }, capabilitiesLoading: false,
  shared: false, error: '', notice: '', skillId: undefined,
  setError: vi.fn(), setSkillId: vi.fn(), refreshCapabilities: vi.fn(), refreshSkills: vi.fn(),
  refreshSession: vi.fn(), selectSession: vi.fn(), deleteSession: vi.fn(), stop: vi.fn(),
  send: controls.send, discuss: controls.discuss, prepareWorkspace: controls.prepare,
  prepareCollaboration: controls.prepare, newConversation: controls.newConversation, setTaskCode: controls.setTaskCode,
}) }))
vi.mock('@/assistant/ragApi', async original => ({ ...await original<typeof import('@/assistant/ragApi')>(), ragApi: { documents: vi.fn().mockResolvedValue([]) } }))
vi.mock('@/assistant/CollaborationPanel', () => ({ CollaborationPanel: () => null }))
vi.mock('@/assistant/SkillLibraryDrawer', () => ({ SkillLibraryDrawer: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/assistant/KnowledgePdfPreview', () => ({ KnowledgePdfPreview: () => null }))

it('shows history from other cases and switches this question without creating a conversation', async () => {
  render(<ConfigProvider theme={{token:{motion:false}}}><App><MemoryRouter><WorkbenchAssistant taskCode="TASK-1" /></MemoryRouter></App></ConfigProvider>)
  fireEvent.click(screen.getByText('最近会话',{selector:'.ant-segmented-item-label'}))
  expect(await screen.findByText('Other history · TASK-2')).toBeTruthy()
  fireEvent.click(screen.getByText('聊天',{selector:'.ant-segmented-item-label'}))
  fireEvent.mouseDown(screen.getByRole('combobox',{name:'本轮咨询任务'}))
  fireEvent.click(await screen.findByText('TASK-2 · Two'))
  expect(controls.setTaskCode).toHaveBeenCalledWith('TASK-2')
  expect(controls.newConversation).not.toHaveBeenCalled()
})
