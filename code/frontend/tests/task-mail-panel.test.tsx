import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import TaskMailPanel from '../src/views/task-object/TaskMailPanel'
import { taskMailApi as api } from '../src/views/task-object/taskMailApi'
import type { TaskMailSnapshot, TaskMailVersion } from '../src/views/task-object/taskMailTypes'

vi.mock('../src/views/task-object/taskMailApi', () => ({ taskMailApi: {
  get: vi.fn(), save: vi.fn(), sync: vi.fn(), review: vi.fn(), version: vi.fn(),
} }))
const version: TaskMailVersion = { id: 7, task_id: 1, parent_version_id: null, review_run_id: 9,
  input_hash: 'inputs', findings_hash: 'findings', origin: 'maker', actor_id: 1,
  changes_summary: '经办人编辑保存', created_at: '2026-11-04T12:00:00Z', language: 'zh',
  recipient: 'isolated@example.test', subject: 'Isolated mail', body: '称呼\n\n待核发票\n\n落款' }
const snapshot: TaskMailSnapshot = { current: version, versions: [version],
  current_review: { run_id: 9, input_hash: 'inputs', findings_hash: 'findings', is_current: true },
  task_input_hash: 'inputs', sync_status: 'synced', sync_error: null,
  reviewed: false, review_record: null, can_edit: true, can_review: false }
const body = () => screen.getByRole('textbox', { name: '正式邮件正文' }) as HTMLTextAreaElement
beforeEach(() => { vi.clearAllMocks(); vi.mocked(api.get).mockResolvedValue(structuredClone(snapshot)) })

describe('shared formal mail', () => {
  it('keeps rejected maker edits and preserves their original version after refresh', async () => {
    vi.mocked(api.save).mockRejectedValue(new Error('409 version changed'))
    render(<TaskMailPanel code="ISOLATED" />)
    await waitFor(() => expect(body().value).toBe(version.body), { timeout: 10000 })
    fireEvent.change(body(), { target: { value: 'Maker unsaved wording' } })
    fireEvent.click(screen.getByRole('button', { name: '保存正式稿' }))
    await screen.findByText(/操作未完成/)
    expect(body().value).toBe('Maker unsaved wording')
    vi.mocked(api.get).mockResolvedValue({ ...snapshot, current: { ...version, id: 8, body: 'Server newer mail' } })
    fireEvent.click(screen.getByRole('button', { name: /刷\s*新/ }))
    await screen.findByText(/服务器已有新稿/)
    expect(body().value).toBe('Maker unsaved wording')
    fireEvent.click(screen.getByRole('button', { name: '保存正式稿' }))
    await waitFor(() => expect(api.save).toHaveBeenCalledTimes(2))
    expect(vi.mocked(api.save).mock.calls[1][1]).toEqual(expect.objectContaining({
      expected_version_id: 7, expected_review_run_id: 9, expected_task_input_hash: 'inputs', body: 'Maker unsaved wording',
    }))
  })

  it('makes checker body read-only and records an explicit exact-version review', async () => {
    const checker = { ...snapshot, can_edit: false, can_review: true }
    vi.mocked(api.get).mockResolvedValue(checker)
    vi.mocked(api.review).mockResolvedValue({ ...checker, reviewed: true })
    const recorded = vi.fn()
    render(<TaskMailPanel code="ISOLATED" onReviewRecorded={recorded} />)
    await waitFor(() => expect(body().value).toBe(version.body), { timeout: 10000 })
    expect(body().readOnly).toBe(true)
    expect(screen.queryByRole('button', { name: '保存正式稿' })).toBeNull()
    expect(api.review).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认已复核当前邮件' }))
    await waitFor(() => expect(recorded).toHaveBeenCalledTimes(1))
    expect(api.review).toHaveBeenCalledWith('ISOLATED', {
      expected_version_id: 7, expected_review_run_id: 9, findings_hash: 'findings',
    })
  })

  it('keeps a failed sync draft and retries through the same command', async () => {
    const failed: TaskMailSnapshot = { ...snapshot, sync_status: 'failed', sync_error: 'SDK failed' }
    vi.mocked(api.get).mockResolvedValue(failed)
    vi.mocked(api.sync).mockResolvedValueOnce(failed).mockResolvedValueOnce({ ...snapshot,
      current: { ...version, id: 8, body: '称呼\n\n落款' } })
    render(<TaskMailPanel code="ISOLATED" />)
    await waitFor(() => expect(body().value).toBe(version.body))
    fireEvent.click(screen.getByRole('button', { name: '同步本轮变化／重试' }))
    await waitFor(() => expect(api.sync).toHaveBeenCalledTimes(1))
    expect(body().value).toBe(version.body)
    await waitFor(() => expect((screen.getByRole('button', { name: '同步本轮变化／重试' }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: '同步本轮变化／重试' }))
    await waitFor(() => expect(body().value).toBe('称呼\n\n落款'))
    expect(api.sync).toHaveBeenCalledTimes(2)
  })

  it('shows the historical body and its old review without changing the maker draft', async () => {
    vi.mocked(api.version).mockResolvedValue({ ...version, body: 'Old immutable mail',
      changes_summary: '此历史版本补充了发票说明', reviews: [{
      id: 2, version_id: 7, review_run_id: 9, actor_id: 3, created_at: '2026-11-04', input_hash: 'inputs', findings_hash: 'findings',
    }] })
    render(<TaskMailPanel code="ISOLATED" />)
    await waitFor(() => expect(body().value).toBe(version.body))
    fireEvent.change(body(), { target: { value: 'Local unsaved draft' } })
    fireEvent.click(screen.getByText('版本与复核记录'))
    fireEvent.mouseDown(screen.getByRole('combobox', { name: '查看邮件旧版本' }))
    fireEvent.click(await screen.findByText(/v7 · 经办人编辑/, { selector: '.ant-select-item-option-content' }))
    await waitFor(() => expect(body().value).toBe('Old immutable mail'))
    expect(screen.getByText('此历史版本补充了发票说明')).toBeTruthy()
    expect(screen.queryByText(version.changes_summary)).toBeNull()
    expect(body().readOnly).toBe(true)
    expect(screen.getByText(/复核人ID 3/)).toBeTruthy()
    expect(api.save).not.toHaveBeenCalled()
  })

  it('prioritizes generating a missing mail and keeps audit metadata out of the empty form', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...snapshot, current: null, versions: [], sync_status: 'not_synced' })
    vi.mocked(api.sync).mockResolvedValue(snapshot)
    render(<TaskMailPanel code="ISOLATED" />)
    const generate = await screen.findByRole('button', { name: '按当前审核生成邮件' })
    expect(screen.queryByRole('textbox', { name: '正式邮件正文' })).toBeNull()
    expect(screen.queryByText(/原稿已保留/)).toBeNull()
    fireEvent.click(generate)
    await waitFor(() => expect(body().value).toBe(version.body))
    expect(api.sync).toHaveBeenCalledTimes(1)
  })
})
