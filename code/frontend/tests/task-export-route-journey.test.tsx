import { useEffect } from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import type { TaskDetail } from '@/types'
import { syntheticRun } from './fixtures/synthetic-review'

const mocks = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  exportExcel: vi.fn(), httpGet: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(),
  api: { taskDetail: mocks.taskDetail, getResults: mocks.getResults, businessReview: mocks.businessReview },
  http: { get: mocks.httpGet } }))
vi.mock('@/supportingExport', () => ({ downloadSupportingMaterialsExcel: mocks.exportExcel }))
vi.mock('@/stores/auth', () => ({ useAuthStore: Object.assign(
  (select: (s: { role: string }) => unknown) => select({ role: 'reviewer' }),
  { getState: () => ({ role: 'reviewer', token: 'isolated-token' }) },
) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ terms: [], matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null, materialDisplayName: () => '隔离材料' }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
import TaskObjectView from '@/views/TaskObjectView'

let routeMounts = 0
function TaskRoute() {
  useEffect(() => { routeMounts += 1 }, [])
  return <TaskObjectView />
}
function deferred() {
  let resolve!: () => void
  let reject!: (reason: Error) => void
  const promise = new Promise<void>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
function mountHistory() {
  let navigate: ReturnType<typeof useNavigate> | undefined
  function HistoryRoutes() {
    navigate = useNavigate()
    return <Routes>
      <Route path="/tasks/:code" element={<TaskRoute />} />
      <Route path="/dashboard" element={<div>隔离待办</div>} />
    </Routes>
  }
  render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/tasks/B?tab=review', '/dashboard', '/tasks/A?tab=review']} initialIndex={2}
      future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <HistoryRoutes />
    </MemoryRouter>
  </App></ConfigProvider>)
  return { get navigate() {
    if (!navigate) throw new Error('MemoryRouter navigation driver is not mounted')
    return navigate
  } }
}
const exportButton = () => screen.getByRole('button', { name: /^(导出明细|导出中…)$/ }) as HTMLButtonElement
async function ready(code: string) {
  await screen.findAllByText(`导出隔离客户${code}`)
  await waitFor(() => expect(mocks.businessReview).toHaveBeenCalledWith(code, expect.anything()))
  await waitFor(() => expect(document.querySelector('[aria-busy="true"]')).toBeNull())
}
beforeEach(() => {
  vi.resetAllMocks()
  routeMounts = 0
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  mocks.taskDetail.mockImplementation(async (code: string) => ({ id: code === 'A' ? 1 : 2, task_code: code,
    borrower: `导出隔离客户${code}`, customer_name: `导出隔离客户${code}`, status: 'pending',
    documents: [], result_counts: {} } as TaskDetail))
  mocks.getResults.mockResolvedValue([])
  mocks.businessReview.mockImplementation(async (code: string) => ({ ...syntheticRun, task_code: code, findings: [] }))
  mocks.httpGet.mockImplementation(async (url: string) => ({ data: {
    task_code: url.includes('/B/') ? 'B' : 'A', required: false, confirmed: true,
    groups: [], materials: [], events: [],
  } }))
  mocks.exportExcel.mockResolvedValue(undefined)
})

it('keeps B export independent after actual history navigation while A is pending, and ignores A settlement while B fails then retries', async () => {
  const oldA = deferred(), currentB = deferred()
  mocks.exportExcel.mockReturnValueOnce(oldA.promise).mockReturnValueOnce(currentB.promise)
  const router = mountHistory()
  await ready('A')
  fireEvent.click(exportButton())
  expect(exportButton().disabled).toBe(true)
  expect(mocks.exportExcel).toHaveBeenCalledExactlyOnceWith('A')
  // Real route-param history transition, skipping the intervening dashboard:
  // this keeps the same TaskObjectView, unlike returning through the dashboard.
  await act(async () => { await router.navigate(-2) })
  await ready('B')
  expect(routeMounts).toBe(1)
  expect.soft(exportButton().disabled).toBe(false)
  expect.soft(exportButton().textContent).toBe('导出明细')
  fireEvent.click(exportButton())
  expect.soft(mocks.exportExcel).toHaveBeenLastCalledWith('B')
  const startedB = mocks.exportExcel.mock.calls.some(([code]) => code === 'B')
  await act(async () => oldA.resolve())
  if (!startedB) return // Before failures above establish B's inherited A wait.
  expect(exportButton().disabled).toBe(true)
  expect(exportButton().textContent).toBe('导出中…')
  await act(async () => currentB.reject(new Error('隔离B导出失败，可重试')))
  expect(await screen.findByText('隔离B导出失败，可重试')).toBeTruthy()
  // The existing Ant message handle can be thenable; allow its own UI timer.
  await waitFor(() => expect(exportButton().disabled).toBe(false), { timeout: 5000 })
  fireEvent.click(exportButton())
  await waitFor(() => expect(mocks.exportExcel.mock.calls.map(([code]) => code)).toEqual(['A', 'B', 'B']))
  await waitFor(() => expect(exportButton().disabled).toBe(false))
}, 180000)

it('does not let an earlier A generation report a local error or finish a fresh A export after A to B to A', async () => {
  const firstA = deferred(), secondA = deferred()
  mocks.exportExcel.mockReturnValueOnce(firstA.promise).mockReturnValueOnce(secondA.promise)
  const router = mountHistory()
  await ready('A')
  fireEvent.click(exportButton())
  await act(async () => { await router.navigate(-2) })
  await ready('B')
  await act(async () => { await router.navigate('/tasks/A?tab=review') })
  await ready('A')
  expect(routeMounts).toBe(1)
  expect.soft(exportButton().disabled).toBe(false)
  fireEvent.click(exportButton())
  expect.soft(mocks.exportExcel).toHaveBeenCalledTimes(2)
  const startedSecond = mocks.exportExcel.mock.calls.length === 2
  await act(async () => firstA.reject(new Error('旧A导出局部错误，不属于当前A请求')))
  expect.soft(screen.queryByText('旧A导出局部错误，不属于当前A请求')).toBeNull()
  if (!startedSecond) return
  // Same code is insufficient: only the current page generation may settle it.
  expect(exportButton().disabled).toBe(true)
  expect(exportButton().textContent).toBe('导出中…')
  await act(async () => secondA.resolve())
  await waitFor(() => expect(exportButton().disabled).toBe(false))
  expect(mocks.exportExcel.mock.calls.map(([code]) => code)).toEqual(['A', 'A'])
}, 180000)
