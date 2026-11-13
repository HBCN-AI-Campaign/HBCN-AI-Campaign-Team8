import { App, ConfigProvider } from 'antd'
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api } from '@/api'
import ExecutionProgress from '@/components/ExecutionProgress'
import Panel from '@/views/task-object/BusinessReviewPanel'
import { useBusinessReview } from '@/views/task-object/hooks/useBusinessReview'
import type { BusinessReviewRun, ExecutionInfo } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

vi.mock('@/api', () => ({ api: { businessReview: vi.fn(), executionProgress: vi.fn(),
  runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn() } }))
const running: ExecutionInfo = { id: 'synthetic-original-execution', job_id: 1, stage: 'review',
  status: 'running', attempts: 1, retryable: false, progress: { phase: 'rules', label: '正在核对合成金额',
    started_at: '2026-11-12T00:00:00Z', updated_at: '2026-11-12T00:01:00Z', total: 9, completed: 4,
    active: [{ id: 'batch-one', label: '金额核对', materials: ['合成合同.pdf'] }] } }
const waiting: ExecutionInfo = { ...running, status: 'interrupted', recovery_pending: true,
  native_status: 'doing', detail: '后台执行进程已失活，等待后台恢复。' }
const finished: ExecutionInfo = { ...running, status: 'completed', recovery_pending: false }
const snapshot = (execution: ExecutionInfo, code = 'A', runId = 3): BusinessReviewRun => ({
  run_id: runId, task_code: code, is_current: true, status: 'needs_review', advisories: {},
  decision_model: { status: 'completed', threshold: .9 }, execution,
  findings: [{ ...syntheticFinding('needs_review', 'ONE'), risk_level: 'medium',
    evidence_refs: [{ text: '真实引用的合成fixture', source: { pdf_file: 'synthetic.pdf', page: 1, bbox: [.1, .2, .4, .5] } }] }],
})
const tick = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(1500) }) }
beforeEach(() => vi.resetAllMocks())
afterEach(() => vi.useRealTimers())

it('continues the original waiting execution to running, reads final committed results, then stops without a POST', async () => {
  vi.useFakeTimers()
  vi.mocked(api.businessReview).mockResolvedValueOnce(snapshot(waiting)).mockResolvedValueOnce(snapshot(finished, 'A', 4))
  vi.mocked(api.executionProgress).mockResolvedValueOnce(running).mockResolvedValueOnce(finished)
  const { result } = renderHook(() => useBusinessReview('A'))
  await act(async () => {})
  await tick()
  expect(api.executionProgress).toHaveBeenCalledTimes(1)
  expect(result.current.review?.run_id).toBe(3)
  expect(result.current.review?.execution?.status).toBe('running')
  await tick()
  expect(api.businessReview).toHaveBeenCalledTimes(2)
  expect(result.current.review?.run_id).toBe(4)
  await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
  expect(api.executionProgress).toHaveBeenCalledTimes(2)
  expect(api.runBusinessReview).not.toHaveBeenCalled()
})

it('keeps polling after running becomes recovery pending and a transient progress read fails', async () => {
  vi.useFakeTimers()
  vi.mocked(api.businessReview).mockResolvedValueOnce(snapshot(running)).mockResolvedValueOnce(snapshot(finished, 'A', 5))
  vi.mocked(api.executionProgress).mockResolvedValueOnce(waiting)
    .mockRejectedValueOnce(new Error('synthetic transient GET failure')).mockResolvedValueOnce(finished)
  const { result } = renderHook(() => useBusinessReview('A'))
  await act(async () => {})
  await tick()
  expect(result.current.review?.execution?.recovery_pending).toBe(true)
  expect(result.current.review?.run_id).toBe(3)
  expect(api.businessReview).toHaveBeenCalledTimes(1)
  await tick()
  expect(result.current.progressError).toBe(true)
  expect(result.current.review?.execution?.recovery_pending).toBe(true)
  await tick()
  expect(result.current.review?.run_id).toBe(5)
  expect(result.current.progressError).toBe(false)
  expect(api.executionProgress).toHaveBeenCalledTimes(3)
  expect(api.runBusinessReview).not.toHaveBeenCalled()
})

it('polls a waiting mutation receipt and discards its pending progress after changing tasks', async () => {
  vi.useFakeTimers()
  let finishOld!: (value: ExecutionInfo) => void
  vi.mocked(api.executionProgress).mockReturnValue(new Promise(resolve => { finishOld = resolve }))
  vi.mocked(api.businessReview).mockResolvedValue(snapshot(finished, 'B', 9))
  const { result, rerender } = renderHook(({ code }) => useBusinessReview(code, false), { initialProps: { code: 'A' } })
  act(() => result.current.applyReview(snapshot(waiting)))
  await tick()
  expect(api.executionProgress).toHaveBeenCalledWith('A')
  rerender({ code: 'B' })
  await act(async () => { await result.current.load() })
  await act(async () => finishOld(running))
  expect(result.current.review?.task_code).toBe('B')
  expect(result.current.review?.run_id).toBe(9)
  await tick()
  expect(api.executionProgress).toHaveBeenCalledTimes(1)
  expect(api.runBusinessReview).not.toHaveBeenCalled()
})

it.each(['interrupted', 'failed', 'completed'] as const)('does not poll a true %s terminal state without a recovery flag', async status => {
  vi.useFakeTimers()
  vi.mocked(api.businessReview).mockResolvedValue(snapshot({ ...running, status, recovery_pending: false }))
  renderHook(() => useBusinessReview('A'))
  await act(async () => {})
  await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
  expect(api.businessReview).toHaveBeenCalledTimes(1)
  expect(api.executionProgress).not.toHaveBeenCalled()
  expect(api.runBusinessReview).not.toHaveBeenCalled()
})

it('shows the real recovery wait, preserves progress counts, blocks mutations, and keeps original evidence readable', () => {
  const locate = vi.fn()
  const view = (execution: ExecutionInfo) => <ConfigProvider theme={{ token: { motion: false } }}><App>
    <ExecutionProgress execution={execution} />
    <Panel code="A" review={snapshot(execution)} loading={false} inline canReview
      onRefresh={vi.fn()} onReviewChanged={vi.fn()} onLocate={locate} />
  </App></ConfigProvider>
  const mounted = render(view(waiting))
  expect(screen.getByText('等待后台恢复，无需重复提交')).toBeTruthy()
  expect(screen.getByText('已完成 4／9 个审核批次')).toBeTruthy()
  expect(screen.queryByText('正在核对合成金额')).toBeNull()
  expect(screen.queryByText(/正在处理：/)).toBeNull()
  expect(screen.getByText(/上次处理中：金额核对 · 合成合同.pdf/)).toBeTruthy()
  expect((screen.getByRole('textbox', { name: '补充本项信息' }) as HTMLTextAreaElement).disabled).toBe(true)
  expect((screen.getByRole('button', { name: /重新审核本项/ }) as HTMLButtonElement).disabled).toBe(true)
  expect((screen.getByRole('button', { name: /确认已核实/ }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: '看原文' }))
  expect(locate).toHaveBeenCalledTimes(1)
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  mounted.rerender(view(finished))
  expect(screen.queryByText('等待后台恢复，无需重复提交')).toBeNull()
  expect((screen.getByRole('button', { name: /重新审核本项/ }) as HTMLButtonElement).disabled).toBe(false)
})
