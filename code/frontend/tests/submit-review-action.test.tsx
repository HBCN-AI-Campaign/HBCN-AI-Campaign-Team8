import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { api } = vi.hoisted(() => ({ api: { listReviewers: vi.fn(), submitReview: vi.fn() } }))
vi.mock('@/api', () => ({ api, apiErrorMessage: (_: unknown, fallback: string) => fallback }))
import SubmitReviewAction from '@/views/task-object/SubmitReviewAction'

function view(code: string, onSubmitted = vi.fn()) {
  return <ConfigProvider theme={{ token: { motion: false } }}><App>
    <SubmitReviewAction key={code} code={code} disabled={false} onSubmitted={onSubmitted} />
  </App></ConfigProvider>
}

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (cause: unknown) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}

const reviewerRows = [{ id: 103, display_name: '复核甲' }, { id: 104, display_name: '复核乙' }]

async function chooseSecondReviewer() {
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '终审复核者' }))
  fireEvent.click(await screen.findByText('复核乙'))
}

describe('explicit final review submission', () => {
  beforeEach(() => { vi.clearAllMocks(); api.listReviewers.mockResolvedValue([{ id: 103, display_name: '测试复核者' }]) })
  it('selects an existing reviewer and waits for the real submit response', async () => {
    let finish!: (value: unknown) => void
    api.submitReview.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    const changed = vi.fn()
    render(view('CASE-A', changed))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    await screen.findByText('测试复核者')
    fireEvent.click(screen.getByRole('button', { name: /确认提交/ }))
    expect(api.submitReview).toHaveBeenCalledWith('CASE-A', 103)
    expect(changed).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: /确认提交/ }))
    expect(api.submitReview).toHaveBeenCalledTimes(1)
    await act(async () => finish({ task_code: 'CASE-A', status: 'to_recheck', assigned_reviewer_id: 103 }))
    expect(changed).toHaveBeenCalledWith(expect.objectContaining({ status: 'to_recheck' }))
  })
  it('preserves a failed action for retry without declaring success', async () => {
    api.submitReview.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ task_code: 'CASE-A', status: 'to_recheck' })
    const changed = vi.fn()
    render(view('CASE-A', changed))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    await screen.findByText('测试复核者')
    fireEvent.click(screen.getByRole('button', { name: '确认提交' }))
    await screen.findByText('提交终审未完成，请重试。')
    expect(changed).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认提交' }))
    await waitFor(() => expect(changed).toHaveBeenCalledTimes(1))
  })
  it('does not deliver an old task submission after switching tasks', async () => {
    let finish!: (value: unknown) => void
    api.submitReview.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    const changedA = vi.fn(), changedB = vi.fn()
    const mounted = render(view('CASE-A', changedA))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    await screen.findByText('测试复核者')
    fireEvent.click(screen.getByRole('button', { name: '确认提交' }))
    mounted.rerender(view('CASE-B', changedB))
    await act(async () => finish({ task_code: 'CASE-A', status: 'to_recheck' }))
    expect(changedA).not.toHaveBeenCalled()
    expect(changedB).not.toHaveBeenCalled()
    expect(screen.queryByText('已提交终审')).toBeNull()
  })

  it('keeps the reviewer selected after reopening when the cancelled read succeeds late', async () => {
    const oldRead = deferred<typeof reviewerRows>(), newRead = deferred<typeof reviewerRows>()
    api.listReviewers.mockReturnValueOnce(oldRead.promise).mockReturnValueOnce(newRead.promise)
    api.submitReview.mockResolvedValue({ task_code: 'CASE-A', status: 'to_recheck', assigned_reviewer_id: 104 })
    render(view('CASE-A'))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    fireEvent.click(screen.getByRole('button', { name: /取\s*消/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    await act(async () => newRead.resolve(reviewerRows))
    await chooseSecondReviewer()
    await act(async () => oldRead.resolve(reviewerRows))
    fireEvent.click(screen.getByRole('button', { name: '确认提交' }))
    await waitFor(() => expect(api.submitReview).toHaveBeenCalledWith('CASE-A', 104))
    expect(api.submitReview).toHaveBeenCalledTimes(1)
  })

  it('ignores the cancelled read failure after the reopened selection is ready', async () => {
    const oldRead = deferred<typeof reviewerRows>(), newRead = deferred<typeof reviewerRows>()
    api.listReviewers.mockReturnValueOnce(oldRead.promise).mockReturnValueOnce(newRead.promise)
    render(view('CASE-A'))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    fireEvent.click(screen.getByRole('button', { name: /取\s*消/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    await act(async () => newRead.resolve(reviewerRows))
    await chooseSecondReviewer()
    await act(async () => oldRead.reject(new Error('old read failed')))
    expect(screen.queryByText('复核者列表读取失败，请重试。')).toBeNull()
    expect(screen.getByRole('button', { name: '确认提交' }).hasAttribute('disabled')).toBe(false)
  })

  it('keeps the reopened read busy when the cancelled read finishes first', async () => {
    const oldRead = deferred<typeof reviewerRows>(), newRead = deferred<typeof reviewerRows>()
    api.listReviewers.mockReturnValueOnce(oldRead.promise).mockReturnValueOnce(newRead.promise)
    render(view('CASE-A'))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    fireEvent.click(screen.getByRole('button', { name: /取\s*消/ }))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    await act(async () => oldRead.resolve(reviewerRows))
    expect(screen.getByRole('combobox', { name: '终审复核者' }).hasAttribute('disabled')).toBe(true)
    expect(screen.getByRole('button', { name: '确认提交' }).hasAttribute('disabled')).toBe(true)
    await act(async () => newRead.resolve(reviewerRows))
    expect(screen.getByRole('combobox', { name: '终审复核者' }).hasAttribute('disabled')).toBe(false)
  })

  it('keeps current read failure, empty retry, and default reviewer selection usable', async () => {
    api.listReviewers.mockRejectedValueOnce(new Error('current failed')).mockResolvedValueOnce([]).mockResolvedValueOnce(reviewerRows)
    api.submitReview.mockResolvedValue({ task_code: 'CASE-A', status: 'to_recheck' })
    render(view('CASE-A'))
    fireEvent.click(screen.getByRole('button', { name: '提交终审' }))
    await screen.findByText('复核者列表读取失败，请重试。')
    fireEvent.click(screen.getByRole('button', { name: '重新读取' }))
    await screen.findByText('暂无可选复核者，请稍后重试。')
    expect(screen.getByRole('button', { name: '确认提交' }).hasAttribute('disabled')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: '重新读取' }))
    await screen.findByText('复核甲')
    fireEvent.click(screen.getByRole('button', { name: '确认提交' }))
    await waitFor(() => expect(api.submitReview).toHaveBeenCalledWith('CASE-A', 103))
  })
})
