import { useEffect } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider, Modal } from 'antd'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { TaskDetail, TaskOut } from '@/types'
import { syntheticRun } from './fixtures/synthetic-review'

const mocks = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  removeTaskDocument: vi.fn(), httpGet: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(),
  api: { taskDetail: mocks.taskDetail, getResults: mocks.getResults,
    businessReview: mocks.businessReview, removeTaskDocument: mocks.removeTaskDocument },
  http: { get: mocks.httpGet } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: Object.assign(
  (select: (s: { role: string; userId: number }) => unknown) => select({ role: 'operator', userId: 1 }),
  { getState: () => ({ role: 'operator', userId: 1, token: 'isolated-token' }) },
) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ terms: [], matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
// No AntD or MaterialSidebar mock: the real static confirm root must outlive
// navigation; capturing an onOk in a fake Modal would not prove this journey.
import TaskObjectView from '@/views/TaskObjectView'

let routeMounts = 0
function TaskRoute() {
  useEffect(() => { routeMounts += 1 }, [])
  return <TaskObjectView />
}
function detail(code: string): TaskDetail {
  return { id: code === 'A' ? 1 : 2, task_code: code, submitted_by: 1,
    customer_name: `删除隔离客户${code}`, borrower: `删除隔离客户${code}`,
    status: 'pending', result_counts: {}, documents: [{ id: code === 'A' ? 11 : 22,
      doc_code: `COMMERCIAL_CONTRACT-${code}`, type_code: 'COMMERCIAL_CONTRACT',
      pdf_file: `uploads/isolated/delete-${code}.pdf`, fields: {} }] } as TaskDetail
}
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(yes => { resolve = yes })
  return { promise, resolve }
}
function mountHistory() {
  let navigate: ReturnType<typeof useNavigate> | undefined
  function HistoryRoutes() {
    navigate = useNavigate()
    return <Routes>
      <Route path="/tasks/:code" element={<TaskRoute />} />
      <Route path="/dashboard" element={<div>删除隔离待办</div>} />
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
async function ready(code: string) {
  await screen.findAllByText(`删除隔离客户${code}`)
  await waitFor(() => expect(mocks.businessReview).toHaveBeenCalledWith(code, expect.anything()))
  await waitFor(() => expect(document.querySelector('[aria-busy="true"]')).toBeNull())
}
async function openDelete() {
  fireEvent.click(await screen.findByRole('button', { name: /^删除商业合同/ }))
  return await screen.findByRole('dialog', { name: '删除商业合同？' })
}
beforeEach(() => {
  vi.resetAllMocks()
  routeMounts = 0
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  mocks.taskDetail.mockImplementation(async (code: string) => detail(code))
  mocks.getResults.mockResolvedValue([])
  mocks.businessReview.mockImplementation(async (code: string) => ({ ...syntheticRun, task_code: code, findings: [] }))
  mocks.httpGet.mockImplementation(async (url: string) => ({ data: {
    task_code: url.includes('/B/') ? 'B' : 'A', required: false, confirmed: true,
    groups: [], materials: [], events: [],
  } }))
  mocks.removeTaskDocument.mockImplementation(async (code: string) => ({ ...detail(code), documents: [] }))
})
afterEach(async () => {
  // Test cleanup only; product does not globally destroy unrelated confirmations.
  await act(async () => { Modal.destroyAll() })
})

it('does not submit A deletion from the real stale static confirm after history navigation has reached B', async () => {
  const router = mountHistory()
  await ready('A')
  const dialog = await openDelete()
  expect(mocks.removeTaskDocument).not.toHaveBeenCalled()
  await act(async () => { await router.navigate(-2) })
  await ready('B')
  expect(routeMounts).toBe(1)
  expect(screen.getByRole('dialog', { name: '删除商业合同？' })).toBe(dialog)
  fireEvent.click(within(dialog).getByRole('button', { name: '删除材料' }))
  if (mocks.removeTaskDocument.mock.calls.length) {
    expect.soft(mocks.removeTaskDocument).toHaveBeenCalledExactlyOnceWith('A', 11)
  }
  expect.soft(mocks.removeTaskDocument).not.toHaveBeenCalled()
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '删除商业合同？' })).toBeNull(), { timeout: 10000 })
  expect(screen.getAllByText('删除隔离客户B').length).toBeGreaterThan(0)
  expect(screen.queryByText('材料已移出本案，原审核结果待更新')).toBeNull()
}, 180000)

it('keeps cancel and same-page confirmation usable, sends once while pending, and ignores its receipt after leaving A', async () => {
  const write = deferred<TaskOut>()
  mocks.removeTaskDocument.mockReturnValue(write.promise)
  const router = mountHistory()
  await ready('A')
  let dialog = await openDelete()
  fireEvent.click(within(dialog).getByRole('button', { name: /取\s*消/ }))
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '删除商业合同？' })).toBeNull())
  expect(mocks.removeTaskDocument).not.toHaveBeenCalled()
  dialog = await openDelete()
  const confirm = within(dialog).getByRole('button', { name: '删除材料' })
  fireEvent.click(confirm)
  fireEvent.click(confirm)
  expect(mocks.removeTaskDocument).toHaveBeenCalledExactlyOnceWith('A', 11)
  await waitFor(() => expect(confirm.className).toContain('loading'))
  expect(screen.getByRole('dialog', { name: '删除商业合同？' })).toBe(dialog)
  // A write already sent before leaving is allowed to finish; this fix does not cancel it.
  await act(async () => { await router.navigate(-2) })
  await ready('B')
  const readsBeforeReceipt = mocks.taskDetail.mock.calls.length
  await act(async () => { write.resolve(detail('A')) })
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '删除商业合同？' })).toBeNull())
  expect(mocks.removeTaskDocument).toHaveBeenCalledTimes(1)
  expect(mocks.taskDetail).toHaveBeenCalledTimes(readsBeforeReceipt)
  expect(screen.getAllByText('删除隔离客户B').length).toBeGreaterThan(0)
  expect(screen.queryByText('材料已移出本案，原审核结果待更新')).toBeNull()
}, 180000)

it('invalidates the original A confirmation even after unmounting through dashboard and opening A again', async () => {
  const router = mountHistory()
  await ready('A')
  const dialog = await openDelete()
  await act(async () => { await router.navigate(-1) })
  expect(await screen.findByText('删除隔离待办')).toBeTruthy()
  expect(screen.getByRole('dialog', { name: '删除商业合同？' })).toBe(dialog)
  await act(async () => { await router.navigate(1) })
  await ready('A')
  expect(routeMounts).toBe(2)
  expect(screen.getByRole('dialog', { name: '删除商业合同？' })).toBe(dialog)
  fireEvent.click(within(dialog).getByRole('button', { name: '删除材料' }))
  if (mocks.removeTaskDocument.mock.calls.length) {
    expect.soft(mocks.removeTaskDocument).toHaveBeenCalledExactlyOnceWith('A', 11)
  }
  expect.soft(mocks.removeTaskDocument).not.toHaveBeenCalled()
  await waitFor(() => expect(screen.queryByRole('dialog', { name: '删除商业合同？' })).toBeNull(), { timeout: 10000 })
  expect(screen.getAllByText('删除隔离客户A').length).toBeGreaterThan(0)
}, 180000)
