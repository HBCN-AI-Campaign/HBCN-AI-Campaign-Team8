import { StrictMode } from 'react'
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api'
import { useBusinessReview } from '@/views/task-object/hooks/useBusinessReview'
import type { BusinessReviewRun } from '@/types'

vi.mock('@/api', () => ({ api: { businessReview: vi.fn() } }))
const snapshot: BusinessReviewRun = { task_code: 'A', run_id: 1, status: 'needs_review',
  is_current: true, findings: [], decision_model: { status: 'completed', threshold: .9 }, advisories: {} }
function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (error: Error) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
beforeEach(() => vi.clearAllMocks())
afterEach(() => vi.useRealTimers())

describe('task page shared review read (isolated synthetic)', () => {
  it('StrictMode and concurrent refreshes share one in-flight GET', async () => {
    const first = deferred<BusinessReviewRun>()
    vi.mocked(api.businessReview).mockReturnValue(first.promise)
    const { result } = renderHook(() => useBusinessReview('A'), { wrapper: StrictMode })
    let refresh!: Promise<BusinessReviewRun | null>
    act(() => { refresh = result.current.load(); void result.current.load() })
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    await act(async () => { first.resolve(snapshot); await refresh })
    expect(result.current.review).toEqual(snapshot)
    expect(result.current.loading).toBe(false)
    expect(result.current.error).toBe(false)
  })

  it('discards the old task response and never shares a request across tasks', async () => {
    const old = deferred<BusinessReviewRun>()
    vi.mocked(api.businessReview).mockImplementation(code => code === 'A' ? old.promise
      : Promise.resolve({ ...snapshot, task_code: 'B', run_id: 2 }))
    const { result, rerender } = renderHook(({ code }) => useBusinessReview(code), { initialProps: { code: 'A' } })
    await act(async () => rerender({ code: 'B' }))
    expect(result.current.review?.task_code).toBe('B')
    await act(async () => old.resolve(snapshot))
    expect(result.current.review?.task_code).toBe('B')
    expect(api.businessReview).toHaveBeenCalledTimes(2)
  })

  it('shows a real read failure, then a user refresh clears it without a mutation', async () => {
    vi.mocked(api.businessReview).mockRejectedValueOnce(new Error('read timeout')).mockResolvedValue(snapshot)
    const { result } = renderHook(() => useBusinessReview('A'))
    await act(async () => {})
    expect(result.current.error).toBe(true)
    expect(result.current.review).toBeNull()
    await act(async () => { await result.current.load() })
    expect(result.current.error).toBe(false)
    expect(result.current.review).toEqual(snapshot)
    expect(api.businessReview).toHaveBeenCalledTimes(2)
  })

  it('a mutation response supersedes an old GET; a material change reads a fresh snapshot', async () => {
    const old = deferred<BusinessReviewRun>()
    const changed = { ...snapshot, run_id: 3 }
    vi.mocked(api.businessReview).mockReturnValueOnce(old.promise).mockResolvedValue(changed)
    const { result } = renderHook(() => useBusinessReview('A'))
    act(() => result.current.applyReview({ ...snapshot, run_id: 2 }))
    await act(async () => old.resolve(snapshot))
    expect(result.current.review?.run_id).toBe(2)
    await act(async () => { await result.current.load(false, true) })
    expect(result.current.review?.run_id).toBe(3)
    expect(api.businessReview).toHaveBeenCalledTimes(2)
  })

  it('reads after a material change cannot reuse a still pending pre-change GET', async () => {
    const old = deferred<BusinessReviewRun>()
    const next = { ...snapshot, run_id: 4 }
    vi.mocked(api.businessReview).mockReturnValueOnce(old.promise).mockResolvedValue(next)
    const { result } = renderHook(() => useBusinessReview('A'))
    await act(async () => { await result.current.load(false, true) })
    expect(result.current.review?.run_id).toBe(4)
    await act(async () => old.resolve(snapshot))
    expect(result.current.review?.run_id).toBe(4)
    expect(api.businessReview).toHaveBeenCalledTimes(2)
  })

  it('polls running execution sequentially and stops at completed', async () => {
    vi.useFakeTimers()
    const second = deferred<BusinessReviewRun>()
    const execution = { id: 'a'.repeat(32), job_id: 1, stage: 'review' as const,
      status: 'running' as const, attempts: 1, retryable: false }
    vi.mocked(api.businessReview).mockResolvedValueOnce({ ...snapshot, execution }).mockReturnValueOnce(second.promise)
    const { result } = renderHook(() => useBusinessReview('A'))
    await act(async () => {})
    await act(async () => { await vi.advanceTimersByTimeAsync(1500) })
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    await act(async () => second.resolve({ ...snapshot, execution: { ...execution, status: 'completed' } }))
    expect(result.current.review?.execution?.status).toBe('completed')
    await act(async () => { await vi.advanceTimersByTimeAsync(15000) })
    expect(api.businessReview).toHaveBeenCalledTimes(2)
  })
})
