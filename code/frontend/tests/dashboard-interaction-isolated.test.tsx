import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import DashboardView from '@/views/DashboardView'
import { api } from '@/api'
import { useAuthStore } from '@/stores/auth'
import type { ParseRunSummary, TaskOut } from '@/types'

vi.mock('@/api', () => ({ api: { listTasks: vi.fn(), listParseRuns: vi.fn(), continueParseTask: vi.fn() },
  apiErrorMessage: (error: Error) => error.message }))

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(yes => { resolve = yes })
  return { promise, resolve }
}
const task = { id: 1, task_code: 'ISOLATED-TASK', borrower: '隔离客户', status: 'pending' } as TaskOut
const run: ParseRunSummary = { id: 'a'.repeat(32), state: 'completed', create_task: true,
  filenames: ['隔离上传.pdf'], task_state: 'failed', task_code: null }
function LocationProbe() {
  const location = useLocation()
  return <output data-testid="dashboard-location">{location.pathname + location.search}</output>
}
function mount() {
  return render(<ConfigProvider theme={{ token: { motion: false } }}><App><MemoryRouter>
    <DashboardView /><LocationProbe />
  </MemoryRouter></App></ConfigProvider>)
}
beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ token: 'isolated-session', role: 'operator' })
  vi.mocked(api.listTasks).mockResolvedValue([])
  vi.mocked(api.listParseRuns).mockResolvedValue([])
})
afterEach(() => { cleanup(); vi.useRealTimers() })

describe('dashboard independent reads and command boundaries (isolated)', () => {
  it('uses the same status condition for overview and search rather than intersecting hidden tabs', async () => {
    vi.mocked(api.listTasks).mockResolvedValue([
      { ...task, task_code: 'REVIEW-TASK', status: 'to_recheck' },
      { ...task, id: 2, task_code: 'COMPLETED-TASK', status: 'completed' },
    ])
    mount()
    await screen.findByText('REVIEW-TASK')
    fireEvent.click(within(screen.getByLabelText('流程数量总览')).getByRole('button', { name: /待复核/ }))
    expect(screen.queryByText('COMPLETED-TASK')).toBeNull()
    fireEvent.mouseDown(screen.getByRole('combobox'))
    fireEvent.click(await screen.findByText('已完成', { selector: '.ant-select-item-option-content' }))
    fireEvent.click(screen.getByRole('button', { name: /查\s*询/ }))
    expect(await screen.findByText('COMPLETED-TASK')).toBeTruthy()
    expect(screen.queryByText('REVIEW-TASK')).toBeNull()
  })

  it.each([
    { status: 'pending' as const, label: '待处理' },
    { status: 'ai_reviewing' as const, label: '智能审核中' },
  ])('an owner sees "补件" on a $status task and opens final', async ({ status, label }) => {
    useAuthStore.setState({ role: 'operator', userId: 7 })
    vi.mocked(api.listTasks).mockResolvedValue([{ ...task, status, submitted_by: 7 }])
    mount()
    const row = (await screen.findByText(task.task_code)).closest('tr')
    expect(row).not.toBeNull()
    expect(within(row!).getByText(label)).toBeTruthy()
    expect(within(row!).queryByText('待复核')).toBeNull()
    expect(within(row!).getByRole('button', { name: '查看详情' })).toBeTruthy()
    fireEvent.click(within(row!).getByRole('button', { name: '补件' }))
    expect(screen.getByTestId('dashboard-location').textContent).toBe('/tasks/' + task.task_code + '?tab=final')
  })

  it('hides "补件" when the task is not owned by the current user', async () => {
    useAuthStore.setState({ role: 'operator', userId: 7 })
    vi.mocked(api.listTasks).mockResolvedValue([{ ...task, status: 'pending', submitted_by: 99 }])
    mount()
    const row = (await screen.findByText(task.task_code)).closest('tr')
    expect(row).not.toBeNull()
    expect(within(row!).queryByRole('button', { name: '补件' })).toBeNull()
    expect(within(row!).getByRole('button', { name: '查看详情' })).toBeTruthy()
  })

  it('shows a returned task while upload progress is still pending', async () => {
    const pending = deferred<ParseRunSummary[]>()
    vi.mocked(api.listTasks).mockResolvedValue([task])
    vi.mocked(api.listParseRuns).mockReturnValue(pending.promise)
    mount()
    await act(async () => {})
    expect(screen.getByText(task.task_code)).toBeTruthy()
    expect(screen.queryByText('发起第一笔审核')).toBeNull()
    await act(async () => pending.resolve([]))
  })

  it('shows returned upload progress while the task list is still pending', async () => {
    const pending = deferred<TaskOut[]>()
    vi.mocked(api.listTasks).mockReturnValue(pending.promise)
    vi.mocked(api.listParseRuns).mockResolvedValue([run])
    mount()
    await act(async () => {})
    expect(screen.getByText('隔离上传.pdf')).toBeTruthy()
    expect(screen.getByRole('button', { name: '继续保存' })).toBeTruthy()
    await act(async () => pending.resolve([]))
  })

  it('refreshing records cannot release an unfinished continue request', async () => {
    const pending = deferred<Awaited<ReturnType<typeof api.continueParseTask>>>()
    vi.mocked(api.listParseRuns).mockResolvedValue([run])
    vi.mocked(api.continueParseTask).mockReturnValue(pending.promise)
    mount()
    await act(async () => {})
    fireEvent.click(screen.getByRole('button', { name: '继续保存' }))
    fireEvent.click(screen.getByRole('button', { name: /刷新任务/ }))
    await act(async () => {})
    const button = screen.getByRole('button', { name: /继续保存/ }) as HTMLButtonElement
    expect(button.disabled).toBe(true)
    fireEvent.click(button)
    expect(api.continueParseTask).toHaveBeenCalledTimes(1)
    await act(async () => pending.resolve({ run_id: run.id }))
  })

  it('keeps polling recovery_pending through a transient GET failure, without another POST', async () => {
    vi.useFakeTimers()
    const recovering: ParseRunSummary = { ...run, state: 'interrupted', task_state: null,
      execution: { id: run.id, job_id: 1, stage: 'parse', status: 'interrupted',
        attempts: 1, retryable: false, recovery_pending: true } }
    vi.mocked(api.listParseRuns).mockResolvedValueOnce([recovering])
      .mockRejectedValueOnce(new Error('isolated transient read'))
      .mockResolvedValue([{ ...recovering, state: 'completed', execution: {
        ...recovering.execution!, status: 'completed', recovery_pending: false } }])
    mount()
    await act(async () => {})
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(api.listParseRuns).toHaveBeenCalledTimes(2)
    expect(screen.getByText('上传处理记录加载失败')).toBeTruthy()
    await act(async () => { await vi.advanceTimersByTimeAsync(5000) })
    expect(api.listParseRuns).toHaveBeenCalledTimes(3)
    expect(screen.queryByText('上传处理记录加载失败')).toBeNull()
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(api.listParseRuns).toHaveBeenCalledTimes(3)
    expect(api.continueParseTask).not.toHaveBeenCalled()
  })
})
