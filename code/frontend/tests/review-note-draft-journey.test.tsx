import { useEffect, useRef, useState } from 'react'
import { App, Card, ConfigProvider } from 'antd'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import Panel from '@/views/task-object/BusinessReviewPanel'
import { useBusinessReview } from '@/views/task-object/hooks/useBusinessReview'
import { api } from '@/api'
import type { BusinessReviewRun } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

vi.mock('@/api', () => ({ api: { businessReview: vi.fn(), runBusinessReview: vi.fn() } }))
const detailRefresh = vi.fn<() => Promise<void>>()
const originalNote = '合成补充说明：请核对实际日历依据，不是原件事实'
function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(yes => { resolve = yes })
  return { promise, resolve }
}
function run(code = 'A', savedNote?: string): BusinessReviewRun {
  return { run_id: savedNote ? 4 : 3, task_code: code, is_current: true, status: 'needs_review',
    advisories: {}, decision_model: { status: 'completed', threshold: .9 },
    findings: ['ONE', 'TWO'].map(id => ({ ...syntheticFinding('needs_review', id),
      risk_level: 'medium', ...(id === 'ONE' && savedNote ? { supplemental_info: savedNote } : {}) })) }
}

// Matches TaskObjectView's actual ownership boundary: the page survives while
// Card.loading or an unavailable review removes the real Panel children.
function Journey({ code = 'A' }: { code?: string }) {
  const { review, loading, error, load, applyReview } = useBusinessReview(code)
  const [taskLoading, setTaskLoading] = useState(false)
  const [target, setTarget] = useState('ONE')
  const [drafts, setDrafts] = useState<{ code: string; notes: Record<string, string> }>({ code, notes: {} })
  const currentCode = useRef(code); currentCode.current = code
  useEffect(() => { setDrafts({ code, notes: {} }); setTarget('ONE'); setTaskLoading(false) }, [code])
  const draftProps = {
    supplementalNotes: drafts.code === code ? drafts.notes : {},
    onSupplementalNoteChange: (id: string, value: string) => {
      if (currentCode.current !== code) return
      setDrafts(previous => ({ code, notes: { ...(previous.code === code ? previous.notes : {}), [id]: value } }))
    },
  }
  return <ConfigProvider theme={{ token: { motion: false } }}><App>
    <div data-testid="run-identity">{review ? `当前读取run${review.run_id}` : '当前审核不可用'}</div>
    {error && <button onClick={() => void load()}>只读恢复审核</button>}
    <button onClick={() => setTarget(value => value === 'ONE' ? 'TWO' : 'ONE')}>切换本项</button>
    <Card loading={taskLoading}>
      {review && <Panel {...draftProps} code={code} review={review} loading={loading} inline canReview
        findingIds={[target]} onRefresh={load} onReviewChanged={applyReview}
        onProcessingFinished={async () => {
          setTaskLoading(true)
          await detailRefresh()
          if (currentCode.current === code) setTaskLoading(false)
        }} />}
    </Card>
  </App></ConfigProvider>
}
const input = () => screen.getByRole('textbox', { name: '补充本项信息' }) as HTMLTextAreaElement
const submit = () => fireEvent.click(screen.getByRole('button', { name: /重新审核本项/ }))
beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(api.businessReview).mockImplementation(async code => run(code))
  vi.mocked(api.runBusinessReview).mockRejectedValue(new Error('synthetic POST rejected before acceptance'))
  detailRefresh.mockResolvedValue(undefined)
})

it('preserves an unaccepted item note through the normal final detail refresh and sends only an explicit retry', async () => {
  const finalRead = deferred<void>()
  detailRefresh.mockReturnValue(finalRead.promise)
  render(<Journey />)
  fireEvent.change(await screen.findByRole('textbox', { name: '补充本项信息' }), { target: { value: originalNote } })
  submit()
  await waitFor(() => expect(detailRefresh).toHaveBeenCalledTimes(1), { timeout: 5000 })
  expect(screen.queryByRole('textbox', { name: '补充本项信息' })).toBeNull()
  await act(async () => finalRead.resolve())
  expect((await screen.findByRole('textbox', { name: '补充本项信息' }) as HTMLTextAreaElement).value).toBe(originalNote)
  expect(screen.getByTestId('run-identity').textContent).toBe('当前读取run3')
  expect(api.runBusinessReview).toHaveBeenCalledExactlyOnceWith('A', undefined, ['ONE'], { supplemental_info: originalNote })
  fireEvent.change(input(), { target: { value: '用户改后的说明' } })
  vi.mocked(api.runBusinessReview).mockResolvedValue(run('A', '用户改后的说明'))
  submit()
  await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledTimes(2))
  expect(api.runBusinessReview).toHaveBeenLastCalledWith('A', undefined, ['ONE'], { supplemental_info: '用户改后的说明' })
})

it('keeps the draft while a failed recovery read makes the result unavailable, then restores it after a read', async () => {
  render(<Journey />)
  fireEvent.change(await screen.findByRole('textbox', { name: '补充本项信息' }), { target: { value: originalNote } })
  vi.mocked(api.businessReview).mockRejectedValue(new Error('synthetic recovery GET failed'))
  submit()
  await screen.findByRole('button', { name: '只读恢复审核' })
  expect(screen.queryByRole('textbox', { name: '补充本项信息' })).toBeNull()
  expect(screen.getByTestId('run-identity').textContent).toBe('当前审核不可用')
  vi.mocked(api.businessReview).mockImplementation(async code => run(code))
  fireEvent.click(screen.getByRole('button', { name: '只读恢复审核' }))
  expect((await screen.findByRole('textbox', { name: '补充本项信息' }) as HTMLTextAreaElement).value).toBe(originalNote)
  expect(api.runBusinessReview).toHaveBeenCalledTimes(1)
})

it('shows the actually saved note after success and keeps the existing draft behaviour through a child remount', async () => {
  const finalRead = deferred<void>()
  detailRefresh.mockReturnValue(finalRead.promise)
  vi.mocked(api.runBusinessReview).mockResolvedValue(run('A', originalNote))
  render(<Journey />)
  fireEvent.change(await screen.findByRole('textbox', { name: '补充本项信息' }), { target: { value: originalNote } })
  submit()
  await waitFor(() => expect(detailRefresh).toHaveBeenCalledTimes(1))
  await act(async () => finalRead.resolve())
  await screen.findByText('本次补充信息')
  expect(screen.getByTestId('run-identity').textContent).toBe('当前读取run4')
  expect(input().value).toBe(originalNote)
  expect(api.runBusinessReview).toHaveBeenCalledTimes(1)
})

it('isolates drafts by finding and task and ignores an old task response', async () => {
  const post = deferred<BusinessReviewRun>()
  vi.mocked(api.runBusinessReview).mockReturnValue(post.promise)
  const mounted = render(<Journey />)
  fireEvent.change(await screen.findByRole('textbox', { name: '补充本项信息' }), { target: { value: originalNote } })
  fireEvent.click(screen.getByRole('button', { name: '切换本项' }))
  expect(input().value).toBe('')
  fireEvent.change(input(), { target: { value: '第二项自己的说明' } })
  fireEvent.click(screen.getByRole('button', { name: '切换本项' }))
  expect(input().value).toBe(originalNote)
  submit()
  mounted.rerender(<Journey code="B" />)
  await screen.findByRole('textbox', { name: '补充本项信息' })
  expect(input().value).toBe('')
  fireEvent.change(input(), { target: { value: 'B任务自己的说明' } })
  await act(async () => post.resolve(run('A', originalNote)))
  expect(input().value).toBe('B任务自己的说明')
  expect(screen.getByTestId('run-identity').textContent).toBe('当前读取run3')
  expect(detailRefresh).not.toHaveBeenCalled()
  expect(api.runBusinessReview).toHaveBeenCalledTimes(1)
})
