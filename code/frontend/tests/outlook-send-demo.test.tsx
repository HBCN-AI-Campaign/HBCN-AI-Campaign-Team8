import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import OutlookSendDemo from '../src/views/task-object/OutlookSendDemo'
import TaskMailPanel from '../src/views/task-object/TaskMailPanel'
import type { TaskMailSnapshot } from '../src/views/task-object/taskMailTypes'

const hook = vi.hoisted(() => ({ command: vi.fn(), refresh: vi.fn(), snapshot: null as TaskMailSnapshot | null }))
vi.mock('../src/views/task-object/useTaskMail', () => ({ useTaskMail: () => ({
  snapshot: hook.snapshot, loading: false, busy: false, error: '', refresh: hook.refresh, command: hook.command,
}) }))
const content = { recipient: 'customer@example.test', subject: 'Synthetic reply', body: 'Current maker wording', language: 'zh' as const }
const snapshot: TaskMailSnapshot = {
  current: { ...content, id: 7, task_id: 1, parent_version_id: null, review_run_id: 9,
    input_hash: 'inputs', findings_hash: 'findings', origin: 'maker', actor_id: 1, changes_summary: '', created_at: '2026-11-10' },
  versions: [], current_review: { run_id: 9, input_hash: 'inputs', findings_hash: 'findings', is_current: true },
  task_input_hash: 'inputs', sync_status: 'synced', sync_error: null, reviewed: false, review_record: null,
  can_edit: true, can_review: false,
}
afterEach(() => { cleanup(); vi.clearAllMocks(); hook.snapshot = null; vi.unstubAllGlobals() })
const open = () => fireEvent.click(screen.getByRole('button', { name: '通过 Outlook 发送' }))

it('carries the current mail and real attachment names into an explicitly simulated dialog', () => {
  render(<OutlookSendDemo content={content} senderEmail="maker@company.example.test"
    attachments={[{ id: 'original-1', name: 'Uploaded contract.pdf' }]} />)
  open()
  const dialog = within(screen.getByRole('dialog'))
  expect((dialog.getByLabelText('Outlook演示公司发件人') as HTMLInputElement).value).toBe('maker@company.example.test')
  expect((dialog.getByLabelText('Outlook演示收件人') as HTMLInputElement).value).toBe(content.recipient)
  expect((dialog.getByLabelText('Outlook演示主题') as HTMLInputElement).value).toBe(content.subject)
  expect((dialog.getByLabelText('Outlook演示正文') as HTMLTextAreaElement).value).toBe(content.body)
  expect(dialog.getByText('仅前端演示，不会实际外发邮件。')).toBeTruthy()
  expect((dialog.getByRole('checkbox', { name: 'Uploaded contract.pdf' }) as HTMLInputElement).checked).toBe(false)
})

it('simulates send entirely locally and reopens with the latest page draft instead of persisting dialog edits', async () => {
  const fetch = vi.fn(); vi.stubGlobal('fetch', fetch)
  const view = render(<OutlookSendDemo content={content} attachments={[{ id: '1', name: 'Existing.pdf' }]} />)
  open()
  fireEvent.change(screen.getByLabelText('Outlook演示正文'), { target: { value: 'Dialog-only wording' } })
  fireEvent.click(screen.getByRole('checkbox', { name: 'Existing.pdf' }))
  fireEvent.click(screen.getByRole('button', { name: '模拟发送' }))
  expect(screen.getByText('演示完成，邮件未实际发送。')).toBeTruthy()
  expect(screen.getByText(/选择 1 份材料；未连接 Outlook/)).toBeTruthy()
  expect(fetch).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: /^关\s*闭$/ }))
  view.rerender(<OutlookSendDemo content={{ ...content, body: 'Latest page wording' }} />)
  open()
  await waitFor(() => expect((screen.getByLabelText('Outlook演示正文') as HTMLTextAreaElement).value).toBe('Latest page wording'))
  expect((screen.getByLabelText('Outlook演示公司发件人') as HTMLInputElement).value).toBe('')
  expect(screen.getByText('暂无可用附件')).toBeTruthy()
})

it('uses the maker unsaved draft without saving, reviewing, or altering the shared formal mail', async () => {
  hook.snapshot = structuredClone(snapshot)
  render(<TaskMailPanel code="ISOLATED-DEMO" attachments={[{ id: '1', name: 'Existing.pdf' }]} />)
  const editor = screen.getByLabelText('正式邮件正文') as HTMLTextAreaElement
  await waitFor(() => expect(editor.value).toBe(content.body))
  fireEvent.change(editor, { target: { value: 'Unsaved maker wording' } })
  open()
  expect((screen.getByLabelText('Outlook演示正文') as HTMLTextAreaElement).value).toBe('Unsaved maker wording')
  fireEvent.change(screen.getByLabelText('Outlook演示正文'), { target: { value: 'Only demo' } })
  fireEvent.click(screen.getByRole('button', { name: '模拟发送' }))
  expect(editor.value).toBe('Unsaved maker wording')
  expect(hook.command).not.toHaveBeenCalled()
  expect(hook.snapshot.current?.body).toBe(content.body)
})

it('keeps checker read-only with no send action', async () => {
  hook.snapshot = { ...structuredClone(snapshot), can_edit: false, can_review: true }
  render(<TaskMailPanel code="ISOLATED-CHECKER" />)
  await waitFor(() => expect((screen.getByLabelText('正式邮件正文') as HTMLTextAreaElement).value).toBe(content.body))
  expect(screen.queryByRole('button', { name: '通过 Outlook 发送' })).toBeNull()
  expect((screen.getByLabelText('正式邮件正文') as HTMLTextAreaElement).readOnly).toBe(true)
})
