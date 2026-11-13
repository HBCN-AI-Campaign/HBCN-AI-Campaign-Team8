import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import type { TaskMailSnapshot } from '@/views/task-object/taskMailTypes'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'

const { api, mail } = vi.hoisted(() => ({
  api: { taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(), runBusinessReview: vi.fn() },
  mail: { get: vi.fn(), save: vi.fn(), sync: vi.fn(), review: vi.fn(), version: vi.fn() },
}))
vi.mock('@/api', () => ({ api,
  http: { get: async () => ({ data: { required: false, confirmed: false, groups: [], materials: [], events: [] } }) },
  apiErrorMessage: (_: unknown, fallback: string) => fallback,
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: object) => unknown) =>
  selector({ role: 'operator', userId: 101, displayName: 'Synthetic maker' }) }))
vi.mock('@/views/task-object/taskMailApi', () => ({ taskMailApi: mail }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null, materialDisplayName: () => '' }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/PaymentReviewSummary', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ matchers: [] }) }))
import TaskObjectView from '@/views/TaskObjectView'

const code = 'ISOLATED-MAIL-WORKSPACE'
const task = (taskCode = code) => ({ id: 1, task_code: taskCode, status: 'ai_reviewing', submitted_by: 101,
  borrower: 'Synthetic borrower', documents: [], drawdown_currency: 'CNY', drawdown_amount: null })
const run = { ...syntheticRun, task_code: code, findings: [syntheticFinding('pass')] }
const snapshot: TaskMailSnapshot = {
  current: { id: 7, task_id: 1, parent_version_id: null, review_run_id: 45, input_hash: 'inputs',
    findings_hash: 'old-findings', origin: 'maker', actor_id: 101, changes_summary: '经办人编辑保存',
    created_at: '2026-11-12', language: 'zh', recipient: '', subject: 'Synthetic subject', body: 'Saved wording' },
  versions: [], current_review: { run_id: 45, input_hash: 'inputs', findings_hash: 'old-findings', is_current: true },
  task_input_hash: 'inputs', sync_status: 'synced', sync_error: null,
  reviewed: false, review_record: null, can_edit: true, can_review: false,
}
function Workspace({ taskCode = code }: { taskCode?: string }) {
  return <ConfigProvider theme={{ token: { motion: false } }}><App><MemoryRouter>
    <TaskObjectView taskCode={taskCode} />
  </MemoryRouter></App></ConfigProvider>
}
const editor = () => screen.getByRole('textbox', { name: '正式邮件正文' }) as HTMLTextAreaElement
const deferred = <T,>() => {
  let resolve!: (value: T) => void
  const promise = new Promise<T>(done => { resolve = done })
  return { promise, resolve }
}
beforeEach(() => {
  vi.clearAllMocks()
  api.taskDetail.mockImplementation(async (taskCode: string) => task(taskCode))
  api.getResults.mockResolvedValue([])
  api.businessReview.mockResolvedValue(run)
  api.runBusinessReview.mockResolvedValue({ ...run, run_id: 46 })
  mail.get.mockResolvedValue(structuredClone(snapshot))
  mail.save.mockResolvedValue(structuredClone(snapshot))
})

// Keep the actual task page, central Card/Tabs, review/read hooks and mail editor.
// The public task-header action starts one review; no fixture component simulates loading.
it.each([false, true])('preserves the maker draft through actual task reload, server mail changed=%s', async changed => {
  render(<Workspace />)
  await waitFor(() => expect(editor().value).toBe('Saved wording'), { timeout: 10000 })
  await waitFor(() => expect((screen.getByRole('button', { name: '全部重新审核' }) as HTMLButtonElement).disabled).toBe(false))
  const originalEditor = editor()
  fireEvent.change(originalEditor, { target: { value: 'Local wording before reviewing again' } })
  fireEvent.change(screen.getByLabelText('正式邮件收件人'), { target: { value: 'local@example.test' } })
  fireEvent.change(screen.getByLabelText('正式邮件主题'), { target: { value: 'Local subject' } })
  const detailRead = deferred<ReturnType<typeof task>>()
  api.taskDetail.mockReturnValueOnce(detailRead.promise)
  const refreshed = { ...snapshot,
    current: { ...snapshot.current!, ...(changed ? { id: 8, body: 'Another saved draft' } : {}) },
    current_review: { ...snapshot.current_review, run_id: 46, findings_hash: 'new-findings' },
    sync_status: 'failed', sync_error: 'Synthetic mail sync failure',
  } satisfies TaskMailSnapshot
  mail.get.mockResolvedValue(refreshed)
  if (changed) mail.save.mockRejectedValue(new Error('Synthetic version conflict'))
  fireEvent.click(screen.getByRole('button', { name: '全部重新审核' }))
  await waitFor(() => expect(api.taskDetail).toHaveBeenCalledTimes(2))
  const loadingBlocked = Boolean(document.querySelector('#task-review-panel [inert]'))
  await act(async () => { detailRead.resolve(task()) })
  await waitFor(() => expect(screen.queryByText('正在读取任务详情')).toBeNull())
  await waitFor(() => expect(editor().value).toBe('Local wording before reviewing again'))
  expect(editor()).toBe(originalEditor)
  expect((screen.getByLabelText('正式邮件收件人') as HTMLInputElement).value).toBe('local@example.test')
  expect((screen.getByLabelText('正式邮件主题') as HTMLInputElement).value).toBe('Local subject')
  expect(loadingBlocked).toBe(true)
  expect(document.querySelector('#task-review-panel [inert]')).toBeNull()
  expect(api.runBusinessReview).toHaveBeenCalledTimes(1)
  expect(api.runBusinessReview).toHaveBeenCalledWith(code, undefined, undefined, { review_mode: 'all' })
  expect(mail.save).not.toHaveBeenCalled()
  await screen.findByText(changed ? /服务器已有新稿/ : '有未保存的编辑；保存后才成为共享正式版本。')
  fireEvent.click(screen.getByRole('button', { name: '保存正式稿' }))
  await waitFor(() => expect(mail.save).toHaveBeenCalledTimes(1))
  expect(mail.save).toHaveBeenCalledWith(code, expect.objectContaining({ expected_version_id: 7,
    expected_review_run_id: changed ? 45 : 46, recipient: 'local@example.test', subject: 'Local subject',
    body: 'Local wording before reviewing again' }))
  if (changed) {
    await screen.findByText(/操作未完成/)
    expect(editor().value).toBe('Local wording before reviewing again')
  }
})

it('rebuilds the mail editor for another task instead of carrying its unsaved wording', async () => {
  const view = render(<Workspace />)
  await waitFor(() => expect(editor().value).toBe('Saved wording'), { timeout: 10000 })
  fireEvent.change(editor(), { target: { value: 'Only this task draft' } })
  const otherCode = 'ISOLATED-OTHER-TASK'
  mail.get.mockResolvedValue({ ...snapshot, current: { ...snapshot.current!, body: 'Other task saved wording' } })
  api.businessReview.mockResolvedValue({ ...run, task_code: otherCode })
  view.rerender(<Workspace taskCode={otherCode} />)
  await waitFor(() => expect(editor().value).toBe('Other task saved wording'))
  expect(screen.queryByDisplayValue('Only this task draft')).toBeNull()
  expect(mail.save).not.toHaveBeenCalled()
  expect(api.runBusinessReview).not.toHaveBeenCalled()
})
