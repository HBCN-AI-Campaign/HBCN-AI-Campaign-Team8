import { App, ConfigProvider } from 'antd'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import Panel from '@/views/task-object/BusinessReviewPanel'
import { useBusinessReview } from '@/views/task-object/hooks/useBusinessReview'
import { api } from '@/api'
import type { BusinessReviewRun, ExecutionInfo } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

vi.mock('@/api', () => ({ api: { businessReview: vi.fn(), executionProgress: vi.fn(),
  runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn() } }))
const execution = (status: ExecutionInfo['status'], recovery = false): ExecutionInfo => ({
  id: 'synthetic-original-job', job_id: 1, stage: 'review', status, attempts: 1,
  retryable: status === 'failed', recovery_pending: recovery,
})
const run = (progress?: ExecutionInfo, reason?: string, id = 3): BusinessReviewRun => ({
  run_id: id, task_code: 'A', is_current: true, status: 'needs_review', advisories: {},
  decision_model: { status: 'completed', threshold: .9 }, execution: progress,
  findings: [{ ...syntheticFinding('needs_review', 'ONE'), risk_level: 'medium',
    ...(reason === undefined ? {} : { resolution: { action: 'acknowledge', actor_id: 7,
      actor_name: '合成经办', recorded_at: '2026-11-12T00:00:00Z', reason } }) }],
})
const deferred = <T,>() => {
  let resolve!: (value: T) => void
  let reject!: (value: Error) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
function Journey() {
  const { review, loading, load, applyReview } = useBusinessReview('A')
  return <ConfigProvider theme={{ token: { motion: false } }}><App>
    <div data-testid="version">{review?.run_id}:{review?.execution?.status ?? 'none'}</div>
    <button onClick={() => applyReview(run({ ...execution('completed'), stage: 'submit' }))}>读取准备状态</button>
    <button onClick={() => applyReview(run(execution('completed')))}>读取普通终态</button>
    <Panel code="A" review={review} loading={loading} canReview inline
      onRefresh={load} onReviewChanged={applyReview} onProcessingFinished={async () => {}} />
  </App></ConfigProvider>
}
const flush = async () => { await act(async () => {}) }
const tick = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(1500) }) }
const reasonInput = () => screen.getByPlaceholderText('处置理由（可空）') as HTMLTextAreaElement
const save = () => screen.getByRole('button', { name: /保存处置/ }) as HTMLButtonElement
const openReason = async () => {
  await flush()
  fireEvent.click(screen.getByRole('button', { name: /确认已核实/ }))
  fireEvent.change(reasonInput(), { target: { value: '用户本次理由R1' } })
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.useFakeTimers()
  vi.mocked(api.businessReview).mockResolvedValue(run())
  vi.mocked(api.resolveBusinessReview).mockResolvedValue(run(undefined, '用户本次理由R1'))
})
afterEach(() => vi.useRealTimers())

it('keeps a preopened resolution draft out of queued/running/recovery writes and follows the original execution to a real terminal snapshot', async () => {
  vi.mocked(api.runBusinessReview).mockResolvedValue(run(execution('queued')))
  vi.mocked(api.executionProgress).mockResolvedValueOnce(execution('running'))
    .mockResolvedValueOnce(execution('interrupted', true)).mockResolvedValueOnce(execution('failed'))
  vi.mocked(api.businessReview).mockResolvedValueOnce(run()).mockResolvedValueOnce(run(execution('failed'), undefined, 4))
  render(<Journey />)
  await openReason()
  fireEvent.click(screen.getByRole('button', { name: /重新审核本项/ }))
  await flush()
  expect(screen.getByTestId('version').textContent).toBe('3:queued')
  // Attempt the actual visible action. On the old product it writes a receipt
  // without execution, causing the real hook to stop its original read chain.
  expect.soft(save().disabled).toBe(true)
  fireEvent.click(save())
  await flush()
  expect.soft(api.resolveBusinessReview).not.toHaveBeenCalled()
  await tick()
  expect.soft(api.executionProgress).toHaveBeenCalledTimes(1)
  expect.soft(screen.getByTestId('version').textContent).toBe('3:running')
  if (!screen.queryByPlaceholderText('处置理由（可空）')) return // Earlier soft failures describe the old lost editor/polling.
  expect(save().disabled).toBe(true)
  expect(reasonInput().disabled).toBe(false) // No local POST: queued/running may still draft.
  expect((screen.getByRole('button', { name: /^取\s*消$/ }) as HTMLButtonElement).disabled).toBe(false)
  fireEvent.change(reasonInput(), { target: { value: '等待期间完善的理由' } })
  await tick()
  expect(screen.getByTestId('version').textContent).toBe('3:interrupted')
  expect(save().disabled).toBe(true)
  expect(reasonInput().value).toBe('等待期间完善的理由')
  await tick()
  expect(screen.getByTestId('version').textContent).toBe('4:failed')
  expect(save().disabled).toBe(true) // New run requires its own explicit disposition opening.
  expect(reasonInput().value).toBe('等待期间完善的理由')
  expect(api.runBusinessReview).toHaveBeenCalledExactlyOnceWith('A', undefined, ['ONE'])
  expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: /确认已核实/ }))
  expect(reasonInput().value).toBe('')
  fireEvent.change(reasonInput(), { target: { value: '等待期间完善的理由' } })
  expect(save().disabled).toBe(false)
  vi.mocked(api.resolveBusinessReview).mockResolvedValue(run(undefined, '等待期间完善的理由', 4))
  fireEvent.click(save())
  await flush()
  expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('A', 'ONE', 'acknowledge', '等待期间完善的理由')
  await tick()
  expect(api.executionProgress).toHaveBeenCalledTimes(3)
})

it('keeps the existing preparation busy boundary on an already open editor and restores ordinary terminal saving', async () => {
  render(<Journey />)
  await openReason()
  fireEvent.click(screen.getByRole('button', { name: '读取准备状态' }))
  expect.soft(save().disabled).toBe(true)
  fireEvent.click(save())
  await flush()
  expect.soft(api.resolveBusinessReview).not.toHaveBeenCalled()
  if (!screen.queryByPlaceholderText('处置理由（可空）')) return
  fireEvent.click(screen.getByRole('button', { name: '读取普通终态' }))
  expect(save().disabled).toBe(false)
  fireEvent.click(save())
  await flush()
  expect(api.resolveBusinessReview).toHaveBeenCalledTimes(1)
})

it('does not accept a new reason R2 while the explicit R1 save is pending and then close it as though R2 was saved', async () => {
  const post = deferred<BusinessReviewRun>()
  vi.mocked(api.resolveBusinessReview).mockReturnValue(post.promise)
  render(<Journey />)
  await openReason()
  fireEvent.click(save())
  await flush()
  expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('A', 'ONE', 'acknowledge', '用户本次理由R1')
  expect.soft(reasonInput().disabled || reasonInput().readOnly).toBe(true)
  // jsdom fireEvent bypasses disabled controls, so emulate the browser's actual
  // input availability instead of forcing an impossible disabled input event.
  if (!reasonInput().disabled && !reasonInput().readOnly) fireEvent.change(reasonInput(), { target: { value: '未提交的新理由R2' } })
  expect.soft(reasonInput().value).toBe('用户本次理由R1')
  await act(async () => post.resolve(run(undefined, '用户本次理由R1')))
  expect(screen.queryByPlaceholderText('处置理由（可空）')).toBeNull()
  expect(screen.getByText(/合成经办.*用户本次理由R1/)).toBeTruthy()
  expect(api.resolveBusinessReview).toHaveBeenCalledTimes(1)
})

it('retains R1 and unlocks after an unconfirmed save so a revised R2 requires its own explicit request', async () => {
  const post = deferred<BusinessReviewRun>()
  vi.mocked(api.resolveBusinessReview).mockReturnValueOnce(post.promise)
  render(<Journey />)
  await openReason()
  fireEvent.click(save())
  await flush()
  expect.soft(reasonInput().disabled || reasonInput().readOnly).toBe(true)
  await act(async () => post.reject(new Error('synthetic response lost')))
  expect(reasonInput().value).toBe('用户本次理由R1')
  expect(reasonInput().disabled || reasonInput().readOnly).toBe(false)
  expect(screen.getByText('处置保存结果未确认，理由草稿已保留；请先刷新核对，勿重复提交。')).toBeTruthy()
  fireEvent.change(reasonInput(), { target: { value: '失败后明确修改的R2' } })
  expect(api.resolveBusinessReview).toHaveBeenCalledTimes(1)
  vi.mocked(api.resolveBusinessReview).mockResolvedValue(run(undefined, '失败后明确修改的R2'))
  fireEvent.click(save())
  await flush()
  expect(api.resolveBusinessReview).toHaveBeenLastCalledWith('A', 'ONE', 'acknowledge', '失败后明确修改的R2')
  expect(api.resolveBusinessReview).toHaveBeenCalledTimes(2)
})

it('restores draft saving after a rejected rerun recovers only the unchanged ordinary result', async () => {
  vi.mocked(api.runBusinessReview).mockRejectedValue(new Error('synthetic rerun rejected'))
  render(<Journey />)
  await openReason()
  fireEvent.click(screen.getByRole('button', { name: /重新审核本项/ }))
  await flush()
  expect(save().disabled).toBe(true)
  await tick()
  await tick()
  expect(screen.getByTestId('version').textContent).toBe('3:none')
  expect(reasonInput().value).toBe('用户本次理由R1')
  expect(reasonInput().disabled).toBe(false)
  expect(save().disabled).toBe(false)
  expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  expect(api.runBusinessReview).toHaveBeenCalledTimes(1)
  expect(api.businessReview).toHaveBeenCalledTimes(4) // Initial read plus bounded recovery reads.
  expect(api.executionProgress).not.toHaveBeenCalled()
  fireEvent.click(save())
  await flush()
  expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('A', 'ONE', 'acknowledge', '用户本次理由R1')
})
