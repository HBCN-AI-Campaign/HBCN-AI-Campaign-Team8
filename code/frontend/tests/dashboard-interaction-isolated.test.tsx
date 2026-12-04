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

it('A2 distinguishes business metadata without loan placeholders for guarantees', async () => {
  vi.mocked(api.listTasks).mockResolvedValue([
    { ...task, task_code: 'LOAN-A2', rule_set_id: 'disbursement', review_kind: 'general',
      loan_contract_numbers: ['LOAN-CONTRACT-A2'], drawdown_currency: 'USD', drawdown_amount: '1200' },
    { ...task, id: 2, task_code: 'CORP-A2', rule_set_id: 'guarantee_corporate', review_kind: 'guarantee',
      borrower: 'LEGACY-BORROWER', customer_name_zh: '真实公司客户', loan_contract_numbers: ['LEGACY-CONTRACT'],
      drawdown_currency: 'USD', drawdown_amount: '999999' },
    { ...task, id: 3, task_code: 'PERSON-A2', rule_set_id: 'guarantee_personal',
      customer_name_en: 'Actual Customer', status: 'completed' },
  ])
  mount()
  const corp = (await screen.findByText('CORP-A2')).closest('tr')!
  expect(within(corp).getByText('公司担保')).toBeTruthy()
  expect(within(corp).getByText('真实公司客户')).toBeTruthy()
  for (const text of ['LEGACY-BORROWER', 'LEGACY-CONTRACT', '待核实', '未提取到合同号']) {
    expect(within(corp).queryByText(text)).toBeNull()
  }
  expect(corp.textContent).not.toContain('999,999')
  const business = within(screen.getByRole('group', { name: '业务筛选' }))
  fireEvent.click(business.getByRole('button', { name: /^担\s*保$/ }))
  expect(screen.queryByText('LOAN-A2')).toBeNull()
  expect(screen.getByText('PERSON-A2')).toBeTruthy()
  fireEvent.click(screen.getByText('发起审核').closest('button')!)
  expect(screen.getByTestId('dashboard-location').textContent).toBe('/create?business=guarantee')
  expect(screen.queryByRole('columnheader', { name: '提款金额' })).toBeNull()
  expect(screen.queryByRole('columnheader', { name: '贷款合同' })).toBeNull()
  const counts = within(screen.getByLabelText('流程数量总览'))
  expect(counts.getByText('待处理').closest('button')!.textContent).toContain('1')
  expect(counts.getByText('已完成').closest('button')!.textContent).toContain('1')
  fireEvent.click(business.getByRole('button', { name: /^贷\s*款$/ }))
  expect(screen.queryByText('CORP-A2')).toBeNull()
  expect(screen.getByText('LOAN-CONTRACT-A2')).toBeTruthy()
  expect(screen.getByText(/USD 1,200/)).toBeTruthy()
  expect(screen.getByRole('columnheader', { name: '借款人（客户名）' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '查看详情' }))
  expect(screen.getByTestId('dashboard-location').textContent).toBe('/tasks/LOAN-A2')
})

describe('dashboard independent reads and command boundaries (isolated)', () => {
  it.each([false, true])('FE-001 reviewer has no create action (hasTasks=%s)', async (hasTasks) => {
    useAuthStore.setState({ role: 'reviewer' })
    vi.mocked(api.listTasks).mockResolvedValue(hasTasks ? [task] : [])
    mount()
    await act(async () => {})
    expect(screen.queryByText('发起审核')).toBeNull()
    expect(screen.queryByText('发起第一笔审核')).toBeNull()
    if (hasTasks) expect(screen.getByText(task.task_code)).toBeTruthy()
    else expect(screen.getByText('暂无可查看的审核任务，待经办人提交后可在此查看')).toBeTruthy()
  })

  it('FE-001 operator keeps both create actions and navigation', async () => {
    mount()
    await act(async () => {})
    expect(screen.getByText('发起审核')).toBeTruthy()
    fireEvent.click(screen.getByText('发起第一笔审核').closest('button')!)
    expect(screen.getByTestId('dashboard-location').textContent).toBe('/create')
  })

  it('FE-001 reviewer filtered empty state still clears filters', async () => {
    useAuthStore.setState({ role: 'reviewer' })
    vi.mocked(api.listTasks).mockResolvedValue([task])
    mount()
    await act(async () => {})
    fireEvent.click(within(screen.getByLabelText('流程数量总览')).getByText('已完成').closest('button')!)
    expect(screen.getByText('没有符合筛选条件的任务')).toBeTruthy()
    fireEvent.click(screen.getByText('清除全部筛选').closest('button')!)
    expect(screen.getByText(task.task_code)).toBeTruthy()
  })

  it('distinguishes real review terminal states from the business stage in task rows', async () => {
    const execution = { id: 'isolated-review', job_id: 1, stage: 'review' as const,
      status: 'completed' as const, attempts: 1, retryable: false, recovery_pending: false }
    vi.mocked(api.listTasks).mockResolvedValue([
      { ...task, task_code: 'ENDED', status: 'ai_reviewing', execution },
      { ...task, task_code: 'FAILED', status: 'ai_reviewing', execution: { ...execution, status: 'failed' } },
      { ...task, task_code: 'INTERRUPTED', status: 'ai_reviewing', execution: { ...execution, status: 'interrupted' } },
      { ...task, task_code: 'RECOVERING', status: 'ai_reviewing', execution: { ...execution, status: 'interrupted', recovery_pending: true } },
      { ...task, task_code: 'RUNNING', status: 'ai_reviewing', execution: { ...execution, status: 'running' } },
      { ...task, task_code: 'QUEUED', status: 'ai_reviewing', execution: { ...execution, status: 'queued' } },
      { ...task, task_code: 'UNKNOWN', status: 'ai_reviewing', execution: null },
      { ...task, task_code: 'CHECKER', status: 'to_recheck', execution },
      { ...task, task_code: 'ARCHIVED', status: 'completed', execution },
      { ...task, task_code: 'PARSE', status: 'ai_reviewing', execution: { ...execution, stage: 'parse' } },
    ])
    mount()
    await screen.findByText('ENDED')
    const expected: Record<string, string> = { ENDED: '审核已结束，待处理', FAILED: '审核执行失败',
      INTERRUPTED: '审核执行已中断', RECOVERING: '等待恢复审核', RUNNING: '智能审核中',
      QUEUED: '智能审核中', UNKNOWN: '智能审核中', CHECKER: '待复核', ARCHIVED: '已完成', PARSE: '智能审核中' }
    for (const [code, label] of Object.entries(expected)) {
      const row = screen.getByText(code).closest('tr')!
      expect(within(row).getByText(label)).toBeTruthy()
      expect(within(row).getByRole('button', { name: '查看详情' })).toBeTruthy()
    }
    expect(api.continueParseTask).not.toHaveBeenCalled()
  })

  it('uses the same status condition for overview and search rather than intersecting hidden tabs', async () => {
    vi.mocked(api.listTasks).mockResolvedValue([
      { ...task, task_code: 'REVIEW-TASK', status: 'to_recheck' },
      { ...task, id: 2, task_code: 'COMPLETED-TASK', status: 'completed' },
    ])
    mount()
    await screen.findByText('REVIEW-TASK')
    fireEvent.click(within(screen.getByLabelText('流程数量总览')).getByText('待复核').closest('button')!)
    expect(screen.queryByText('COMPLETED-TASK')).toBeNull()
    fireEvent.mouseDown(screen.getByRole('combobox', { hidden: true }))
    fireEvent.click(await screen.findByText('已完成', { selector: '.ant-select-item-option-content' }))
    fireEvent.click(screen.getByText(/^查\s*询$/).closest('button')!)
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
    // These unique labels avoid repeated full-page Ant Design style calculations.
    fireEvent.click(screen.getByText('继续保存').closest('button')!)
    fireEvent.click(screen.getByText('刷新任务').closest('button')!)
    await act(async () => {})
    const button = screen.getByText('继续保存').closest('button')!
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
