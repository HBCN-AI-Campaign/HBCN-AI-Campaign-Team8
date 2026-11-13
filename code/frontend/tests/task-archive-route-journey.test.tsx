import { useEffect } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider, Modal } from 'antd'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { TaskDetail, TaskOut } from '@/types'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(), completeTask: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(), api,
  http: { get: async () => ({ data: { task_code: 'A', required: false, confirmed: true,
    groups: [], materials: [], events: [] } }) },
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: Object.assign(
  (select: (s: { role: string }) => unknown) => select({ role: 'reviewer' }),
  { getState: () => ({ role: 'reviewer', token: 'isolated-token' }) },
) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ terms: [], matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
// The archive button, useChecks, routing and the static AntD Modal are real.
// Unrelated expensive task sections are isolated, not the confirmation/onOk.
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/PaymentReviewSummary', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null, materialDisplayName: () => '隔离材料' }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))

import TaskObjectView from '@/views/TaskObjectView'

let taskUnmounts = 0
function TaskRoute() {
  useEffect(() => () => { taskUnmounts += 1 }, [])
  return <TaskObjectView />
}
function mountHistory() {
  let navigate: ReturnType<typeof useNavigate> | undefined
  function HistoryRoutes() {
    navigate = useNavigate()
    return <Routes>
      <Route path="/tasks/:code" element={<TaskRoute />} />
      <Route path="/dashboard" element={<h1>归档旅程隔离待办</h1>} />
    </Routes>
  }
  render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/dashboard', '/tasks/A?tab=review']} initialIndex={1}
      future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><HistoryRoutes /></MemoryRouter>
  </App></ConfigProvider>)
  return { get navigate() {
    if (!navigate) throw new Error('History router is not mounted')
    return navigate
  } }
}
const archivedTask = { id: 111, task_code: 'A', status: 'completed', submitted_by: 101 } as TaskOut
async function openArchive() {
  const button = await screen.findByRole('button', { name: /关闭归档/ }, { timeout: 10000 }) as HTMLButtonElement
  await waitFor(() => expect(button.disabled).toBe(false), { timeout: 10000 })
  fireEvent.click(button)
  return screen.findByRole('dialog', { name: '关闭并归档当前任务' }, { timeout: 10000 })
}
beforeEach(() => {
  vi.clearAllMocks()
  taskUnmounts = 0
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  api.taskDetail.mockResolvedValue({ id: 111, task_code: 'A', borrower: '归档时序隔离客户',
    customer_name: '归档时序隔离客户', status: 'to_recheck', submitted_by: 101, assigned_reviewer_id: 103,
    documents: [], result_counts: {} } as TaskDetail)
  api.getResults.mockResolvedValue([])
  // A real available current review with no outstanding finding permits archive.
  // Mail/version checks remain a backend contract, simulated by the offline POST.
  api.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'A', status: 'pass',
    findings: [syntheticFinding('pass', 'C11-pass')] })
  api.completeTask.mockResolvedValue(archivedTask)
})
afterEach(async () => {
  // Static roots intentionally outlive a route; only test cleanup destroys them.
  await act(async () => { Modal.destroyAll() })
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '关闭并归档当前任务' })).toBeNull())
})

describe('archive confirmation stays bound to its opening task page', () => {
  it('does not archive A when its static confirmation is accepted only after browser history unmounts A', async () => {
    const router = mountHistory()
    const dialog = await openArchive()
    expect(api.completeTask).not.toHaveBeenCalled()
    // This is history navigation, analogous to the browser Back control; it is
    // not a synthetic click through the modal mask onto the page return button.
    await act(async () => { await router.navigate(-1) })
    expect(await screen.findByRole('heading', { name: '归档旅程隔离待办' })).toBeTruthy()
    expect(taskUnmounts).toBe(1)
    expect(screen.queryByRole('button', { name: /关闭归档/ })).toBeNull()
    expect(screen.getByRole('dialog', { name: '关闭并归档当前任务' })).toBe(dialog)
    fireEvent.click(within(dialog).getByRole('button', { name: '确认归档' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '关闭并归档当前任务' })).toBeNull(), { timeout: 10000 })
    // Soft assertions retain both the actual request target and expected absence
    // in an effective before receipt, rather than stopping before the API settles.
    if (api.completeTask.mock.calls.length) {
      expect.soft(api.completeTask).toHaveBeenCalledExactlyOnceWith('A', '')
    }
    expect.soft(api.completeTask).not.toHaveBeenCalled()
    expect(screen.getByRole('heading', { name: '归档旅程隔离待办' })).toBeTruthy()
  }, 180000)

  it('keeps same-page cancel harmless and waits for one normal archive receipt before publishing completed', async () => {
    mountHistory()
    const cancelled = await openArchive()
    fireEvent.click(within(cancelled).getByRole('button', { name: /取\s*消/ }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '关闭并归档当前任务' })).toBeNull())
    expect(api.completeTask).not.toHaveBeenCalled()
    let finish!: (value: TaskOut) => void
    api.completeTask.mockImplementation(() => new Promise<TaskOut>(resolve => { finish = resolve }))
    const current = await openArchive()
    const confirm = within(current).getByRole('button', { name: '确认归档' })
    fireEvent.click(confirm)
    await waitFor(() => expect(api.completeTask).toHaveBeenCalledExactlyOnceWith('A', ''))
    fireEvent.click(confirm)
    expect(api.completeTask).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('dialog', { name: '关闭并归档当前任务' })).toBeTruthy()
    expect(document.querySelector('.page-head')?.textContent).not.toContain('已完成')
    await act(async () => { finish(archivedTask) })
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '关闭并归档当前任务' })).toBeNull(), { timeout: 10000 })
    const button = screen.getByRole('button', { name: /关闭归档/ }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    expect(document.querySelector('.page-head')?.textContent).toContain('已完成')
    expect(taskUnmounts).toBe(0)
    expect(api.completeTask).toHaveBeenCalledTimes(1)
  }, 180000)
})
