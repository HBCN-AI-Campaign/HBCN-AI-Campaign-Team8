import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup } from '@testing-library/react'
import TaskMailPanel from '../src/views/task-object/TaskMailPanel'
import { taskMailApi as api } from '../src/views/task-object/taskMailApi'
import type { TaskMailSnapshot, TaskMailVersion } from '../src/views/task-object/taskMailTypes'

vi.mock('../src/views/task-object/taskMailApi', () => ({ taskMailApi: {
  get: vi.fn(), save: vi.fn(), sync: vi.fn(), review: vi.fn(), version: vi.fn(),
} }))

const version: TaskMailVersion = { id: 7, task_id: 1, parent_version_id: null, review_run_id: 9,
  input_hash: 'inputs', findings_hash: 'old-findings', origin: 'maker', actor_id: 1,
  changes_summary: '经办人编辑保存', created_at: '2026-11-10', language: 'zh',
  recipient: '', subject: 'Synthetic draft', body: 'Saved wording' }
const snapshot: TaskMailSnapshot = { current: version, versions: [version],
  current_review: { run_id: 9, input_hash: 'inputs', findings_hash: 'old-findings', is_current: true },
  task_input_hash: 'inputs', sync_status: 'synced', sync_error: null,
  reviewed: false, review_record: null, can_edit: true, can_review: false }

afterEach(() => { cleanup(); vi.clearAllMocks() })

it.each(['inputs', 'updated-inputs'])('keeps a local draft saveable after review refresh with input %s when the server mail is unchanged', async taskInputHash => {
  vi.mocked(api.get).mockResolvedValue(structuredClone(snapshot))
  vi.mocked(api.save).mockResolvedValue(structuredClone(snapshot))
  render(<TaskMailPanel code="ISOLATED-DRAFT-REFRESH" />)
  const editor = await screen.findByRole('textbox', { name: '正式邮件正文' }) as HTMLTextAreaElement
  await waitFor(() => expect(editor.value).toBe('Saved wording'))
  fireEvent.change(editor, { target: { value: 'Maker wording still being edited' } })

  // A new review is stored but its mail synchronization failed. The saved mail
  // therefore remains version 7, while save preconditions now refer to run 10.
  vi.mocked(api.get).mockResolvedValue({ ...snapshot,
    current_review: { ...snapshot.current_review, run_id: 10, findings_hash: 'new-findings' },
    task_input_hash: taskInputHash,
    sync_status: 'failed', sync_error: 'Synthetic sync failure',
  })
  fireEvent.click(screen.getByRole('button', { name: /刷\s*新/ }))
  await screen.findByText('邮件尚未同步本轮结果')
  expect(editor.value).toBe('Maker wording still being edited')
  fireEvent.click(screen.getByRole('button', { name: '保存正式稿' }))
  await waitFor(() => expect(api.save).toHaveBeenCalledOnce())
  expect(api.save).toHaveBeenCalledWith('ISOLATED-DRAFT-REFRESH', expect.objectContaining({
    expected_version_id: 7, expected_review_run_id: 10, expected_task_input_hash: taskInputHash,
    body: 'Maker wording still being edited',
  }))
})

it('keeps the original save preconditions and local wording when the server mail itself changed', async () => {
  vi.mocked(api.get).mockResolvedValue(structuredClone(snapshot))
  vi.mocked(api.save).mockRejectedValue(new Error('Synthetic version conflict'))
  render(<TaskMailPanel code="ISOLATED-DRAFT-CONFLICT" />)
  const editor = await screen.findByRole('textbox', { name: '正式邮件正文' }) as HTMLTextAreaElement
  await waitFor(() => expect(editor.value).toBe('Saved wording'))
  fireEvent.change(editor, { target: { value: 'Local wording to preserve' } })
  vi.mocked(api.get).mockResolvedValue({ ...snapshot,
    current: { ...version, id: 8, body: 'Another saved draft' },
    current_review: { ...snapshot.current_review, run_id: 10 },
  })
  fireEvent.click(screen.getByRole('button', { name: /刷\s*新/ }))
  await screen.findByText(/服务器已有新稿/)
  expect(editor.value).toBe('Local wording to preserve')
  fireEvent.click(screen.getByRole('button', { name: '保存正式稿' }))
  await screen.findByText(/操作未完成/)
  expect(api.save).toHaveBeenCalledWith('ISOLATED-DRAFT-CONFLICT', expect.objectContaining({
    expected_version_id: 7, expected_review_run_id: 9, body: 'Local wording to preserve',
  }))
  expect(editor.value).toBe('Local wording to preserve')
})
