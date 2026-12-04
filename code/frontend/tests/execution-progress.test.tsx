import { act, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ExecutionProgress from '@/components/ExecutionProgress'
import { useBusinessReview } from '@/views/task-object/hooks/useBusinessReview'
import { api } from '@/api'
import type { BusinessReviewRun, ExecutionInfo } from '@/types'

vi.mock('@/api', () => ({ api: { businessReview: vi.fn(), executionProgress: vi.fn() } }))
const execution: ExecutionInfo = { id: 'synthetic-job', job_id: 1, stage: 'review', status: 'running',
  attempts: 1, retryable: false, progress: { phase: 'rules', label: '正在核对材料',
    started_at: '2026-11-05T23:00:00+08:00', updated_at: '2026-11-05T23:01:00+08:00',
    total: 9, completed: 4, active: [{ id: 'batch1', label: '金额核对', materials: ['合同.pdf', '发票.pdf'] }] } }
const snapshot: BusinessReviewRun = { run_id: 1, status: 'needs_review', is_current: true,
  findings: [], advisories: {}, decision_model: { status: 'completed', threshold: .9 }, execution }
afterEach(() => { vi.useRealTimers(); vi.clearAllMocks() })

describe('真实执行进度（隔离数据）', () => {
  it('紧凑进度保留真实批次，默认收起并在更新后保留展开状态', () => {
    const { container, rerender } = render(<ExecutionProgress compact execution={execution} />)
    const details = container.querySelector('details')!
    expect(details.open).toBe(false)
    expect(screen.getByText('已完成 4／9 个审核批次')).toBeTruthy()
    fireEvent.click(details.querySelector('summary')!)
    expect(details.open).toBe(true)
    rerender(<ExecutionProgress compact execution={{ ...execution, progress: { ...execution.progress!, completed: 5 } }} />)
    expect(details.open).toBe(true)
    expect(screen.getByText('已完成 5／9 个审核批次')).toBeTruthy()
  })

  it('时间流逝只改变已用时，不改变服务端批次和材料', () => {
    vi.useFakeTimers(); vi.setSystemTime(new Date('2026-11-05T23:02:00+08:00'))
    render(<ExecutionProgress execution={execution} />)
    expect(screen.getByText('已完成 4／9 个审核批次')).toBeTruthy()
    expect(screen.getByText(/金额核对 · 合同.pdf、发票.pdf/)).toBeTruthy()
    act(() => vi.advanceTimersByTime(120000))
    expect(screen.getByText('已完成 4／9 个审核批次')).toBeTruthy()
    expect(screen.getByText(/已用时 4分00秒/)).toBeTruthy()
    expect(screen.queryByText(/synthetic-job|batch1|第4组/)).toBeNull()
  })

  it('轮询小回执，处理中保留原结论，终态才加载完整新结果', async () => {
    vi.useFakeTimers()
    vi.mocked(api.businessReview).mockResolvedValueOnce(snapshot).mockResolvedValueOnce({ ...snapshot,
      run_id: 2, execution: { ...execution, status: 'completed' } })
    vi.mocked(api.executionProgress).mockResolvedValueOnce({ ...execution,
      progress: { ...execution.progress!, completed: 5 } }).mockResolvedValueOnce({ ...execution, status: 'completed' })
    const { result } = renderHook(() => useBusinessReview('A'))
    await act(async () => {})
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    expect(result.current.review?.run_id).toBe(1)
    expect(result.current.review?.execution?.progress?.completed).toBe(5)
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(api.executionProgress).toHaveBeenCalledTimes(2)
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(result.current.review?.run_id).toBe(2)
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(api.executionProgress).toHaveBeenCalledTimes(2)
  })

  it('进度读取暂时失败保留最后真实值，随后自动恢复', async () => {
    vi.useFakeTimers()
    vi.mocked(api.businessReview).mockResolvedValue(snapshot)
    vi.mocked(api.executionProgress).mockRejectedValueOnce(new Error('synthetic unavailable')).mockResolvedValue(execution)
    const { result } = renderHook(() => useBusinessReview('A'))
    await act(async () => {})
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(result.current.progressError).toBe(true)
    expect(result.current.review).toEqual(snapshot)
    expect(result.current.error).toBe(false)
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(result.current.progressError).toBe(false)
    expect(api.businessReview).toHaveBeenCalledTimes(1)
  })

  it('终态完整结果读取失败后继续恢复，不把进度完成冒充新结论', async () => {
    vi.useFakeTimers()
    vi.mocked(api.businessReview).mockResolvedValueOnce(snapshot)
      .mockRejectedValueOnce(new Error('synthetic final read timeout'))
      .mockResolvedValueOnce({ ...snapshot, run_id: 3, execution: { ...execution, status: 'completed' } })
    vi.mocked(api.executionProgress).mockResolvedValue({ ...execution, status: 'completed' })
    const { result } = renderHook(() => useBusinessReview('A'))
    await act(async () => {})
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(result.current.review).toBeNull()
    expect(result.current.error).toBe(true)
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(result.current.review?.run_id).toBe(3)
    expect(result.current.error).toBe(false)
    expect(api.businessReview).toHaveBeenCalledTimes(3)
    expect(api.executionProgress).toHaveBeenCalledTimes(1)
  })
})
