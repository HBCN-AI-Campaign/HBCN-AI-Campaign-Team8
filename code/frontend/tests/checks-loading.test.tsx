import { StrictMode, useEffect } from 'react'
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MessageInstance } from 'antd/es/message/interface'
import { api } from '@/api'
import { useChecks } from '@/views/task-object/hooks/useChecks'
import type { CheckResult, TaskDetail } from '@/types'

vi.mock('@/api', () => ({ api: { taskDetail: vi.fn(), getResults: vi.fn() } }))
const detail = { task_code: 'A', documents: [], status: 'to_recheck' } as unknown as TaskDetail
const rows = [{ rule_id: 'R01S01', status: 'warn', detail: [] }] as unknown as CheckResult[]
function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (error: Error) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
function usePage(code = 'A') {
  const checks = useChecks(code, 'isolated', {} as MessageInstance)
  useEffect(() => { void checks.load().catch(() => {}) }, [checks.load])
  return checks
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(api.taskDetail).mockResolvedValue(detail)
  vi.mocked(api.getResults).mockResolvedValue(rows)
})

describe('independent task reads (offline synthetic)', () => {
  it('StrictMode and overlapping loads share one detail/results pair', async () => {
    const pending = deferred<TaskDetail>()
    vi.mocked(api.taskDetail).mockReturnValue(pending.promise)
    const { result } = renderHook(() => usePage(), { wrapper: StrictMode })
    let loading!: Promise<TaskDetail | undefined>
    act(() => { loading = result.current.load() })
    expect(api.taskDetail).toHaveBeenCalledTimes(1)
    expect(api.getResults).toHaveBeenCalledTimes(1)
    await act(async () => { pending.resolve(detail); await loading })
    expect(result.current.detail).toEqual(detail)
    expect(result.current.results).toEqual(rows)
  })

  it('a failed result read keeps the successful detail and can recover independently', async () => {
    vi.mocked(api.getResults).mockRejectedValueOnce(new Error('timeout'))
    const { result } = renderHook(() => usePage())
    await act(async () => {})
    expect(result.current.detail).toEqual(detail)
    expect(result.current.loadError).toBe(false)
    expect(result.current.resultsError).toBe(true)
    await act(async () => { await result.current.refreshResults() })
    expect(result.current.results).toEqual(rows)
    expect(result.current.resultsError).toBe(false)
    expect(api.taskDetail).toHaveBeenCalledTimes(1)
  })

  it('shows detail before slow results settle while load still awaits both reads', async () => {
    const task = deferred<TaskDetail>()
    const results = deferred<CheckResult[]>()
    vi.mocked(api.taskDetail).mockReturnValue(task.promise)
    vi.mocked(api.getResults).mockReturnValue(results.promise)
    const { result } = renderHook(() => usePage())
    let settled = false
    act(() => { void result.current.load().then(() => { settled = true }, () => { settled = true }) })
    expect(api.taskDetail).toHaveBeenCalledTimes(1)
    expect(api.getResults).toHaveBeenCalledTimes(1)
    await act(async () => task.resolve(detail))
    expect(result.current.detail).toEqual(detail)
    expect(result.current.loadError).toBe(false)
    expect(result.current.loading).toBe(false)
    expect(settled).toBe(false)
    await act(async () => results.reject(new Error('results timeout')))
    expect(settled).toBe(true)
    expect(result.current.detail).toEqual(detail)
    expect(result.current.resultsError).toBe(true)
  })

  it('a failed detail read still accepts successful results without inventing a task', async () => {
    vi.mocked(api.taskDetail).mockRejectedValueOnce(new Error('timeout'))
    const { result } = renderHook(() => usePage())
    await act(async () => {})
    expect(result.current.detail).toBeNull()
    expect(result.current.loadError).toBe(true)
    expect(result.current.results).toEqual(rows)
    expect(result.current.resultsError).toBe(false)
  })

  it('late pre-write or previous-task reads cannot overwrite newer detail/results', async () => {
    const pending = deferred<TaskDetail>()
    vi.mocked(api.taskDetail).mockReturnValueOnce(pending.promise)
    const { result, rerender } = renderHook(({ code }) => usePage(code), { initialProps: { code: 'A' } })
    act(() => result.current.setDetail({ ...detail, borrower: 'written' }))
    await act(async () => { await result.current.load() })
    expect(api.taskDetail).toHaveBeenCalledTimes(2)
    vi.mocked(api.taskDetail).mockResolvedValue({ ...detail, task_code: 'B' })
    await act(async () => rerender({ code: 'B' }))
    await act(async () => pending.resolve({ ...detail, borrower: 'old' }))
    expect(result.current.detail?.task_code).toBe('B')
    expect(result.current.loadError).toBe(false)
  })
})
