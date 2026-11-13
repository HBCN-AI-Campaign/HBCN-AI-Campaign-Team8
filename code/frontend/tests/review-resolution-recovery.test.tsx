import { useEffect, useState } from 'react'
import { App, ConfigProvider } from 'antd'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import Panel from '@/views/task-object/BusinessReviewPanel'
import { api } from '@/api'
import type { BusinessReviewRun } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

vi.mock('@/api', () => ({ api: { resolveBusinessReview: vi.fn(), runBusinessReview: vi.fn(), businessReview: vi.fn() } }))
const refresh = vi.fn<(silent?: boolean, afterChange?: boolean) => Promise<BusinessReviewRun | null>>()
const changed = vi.fn()
const draft = '合成核实依据，响应未确认时应保留'
const recoveredMessage = '保存响应未确认，已读取服务端处置记录；请核对记录，未重复提交。'
const unconfirmedMessage = '处置保存结果未确认，理由草稿已保留；请先刷新核对，勿重复提交。'

function run(code = 'A', resolved = false): BusinessReviewRun {
  return { run_id: code === 'A' ? 3 : 4, task_code: code, is_current: true,
    status: resolved ? 'ready_for_approval' : 'needs_review', advisories: {},
    decision_model: { status: 'completed', threshold: .9 },
    findings: [{ ...syntheticFinding('needs_review', 'ONE'), risk_level: 'medium',
      ...(resolved ? { resolution: { action: 'acknowledge', actor_id: 7,
        actor_name: '合成经办', recorded_at: '2026-11-11T00:00:00Z', reason: draft } } : {}) }] }
}
function Harness({ code = 'A' }: { code?: string }) {
  const [review, setReview] = useState(() => run(code))
  useEffect(() => { setReview(run(code)) }, [code])
  return <ConfigProvider theme={{ token: { motion: false } }}><App>
    <Panel code={code} review={review} loading={false} canReview inline
      onRefresh={refresh} onReviewChanged={next => { changed(next); setReview(next) }} />
  </App></ConfigProvider>
}
function editReason(text = draft) {
  fireEvent.click(screen.getByRole('button', { name: /确认已核实/ }))
  fireEvent.change(screen.getByPlaceholderText('处置理由（可空）'), { target: { value: text } })
}
function save() { fireEvent.click(screen.getByRole('button', { name: '保存处置' })) }
function expectOneWriteAndRead() {
  expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('A', 'ONE', 'acknowledge', draft)
  expect(api.businessReview).toHaveBeenCalledExactlyOnceWith('A', { silent: true })
  expect(refresh).not.toHaveBeenCalled()
  expect(api.runBusinessReview).not.toHaveBeenCalled()
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(api.resolveBusinessReview).mockRejectedValue(new Error('synthetic response connection lost'))
})

it('reads an already saved resolution once after response loss and shows the server record without claiming this save succeeded', async () => {
  const saved = run('A', true)
  vi.mocked(api.businessReview).mockResolvedValue(saved)
  render(<Harness />)
  editReason(); save()
  await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(1))
  await screen.findByText(recoveredMessage)
  expectOneWriteAndRead()
  expect(changed).toHaveBeenCalledExactlyOnceWith(saved)
  expect(screen.getByText('已登记处置 · 查看记录')).toBeTruthy()
  expect(screen.queryByPlaceholderText('处置理由（可空）')).toBeNull()
  expect(screen.queryByText('审核处置和理由已记录')).toBeNull()
})

it.each(['not-saved', 'read-failed', 'different-run', 'stale-current'] as const)('preserves the reason after an unconfirmed disposition: %s', async outcome => {
  if (outcome === 'read-failed') vi.mocked(api.businessReview).mockRejectedValue(new Error('synthetic GET unavailable'))
  else vi.mocked(api.businessReview).mockResolvedValue(outcome === 'different-run' ? { ...run('A', true), run_id: 99 }
    : outcome === 'stale-current' ? { ...run('A', true), is_current: false } : run())
  render(<Harness />)
  editReason(); save()
  await screen.findByText(unconfirmedMessage)
  expectOneWriteAndRead()
  expect((screen.getByPlaceholderText('处置理由（可空）') as HTMLTextAreaElement).value).toBe(draft)
  expect(changed).not.toHaveBeenCalled()
  expect(screen.queryByText('审核处置和理由已记录')).toBeNull()
  await waitFor(() => expect((screen.getByRole('button', { name: '保存处置' }) as HTMLButtonElement).disabled).toBe(false))
})

it('ignores an old task recovery read after switching tasks and preserves the new task reason', async () => {
  let finishRead!: (value: BusinessReviewRun) => void
  vi.mocked(api.businessReview).mockReturnValue(new Promise(resolve => { finishRead = resolve }))
  const mounted = render(<Harness />)
  editReason(); save()
  await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(1))
  mounted.rerender(<Harness code="B" />)
  await waitFor(() => expect(screen.queryByPlaceholderText('处置理由（可空）')).toBeNull())
  editReason('新案件自己的核实依据')
  await act(async () => finishRead(run('A', true)))
  expectOneWriteAndRead()
  expect(changed).not.toHaveBeenCalled()
  expect((screen.getByPlaceholderText('处置理由（可空）') as HTMLTextAreaElement).value).toBe('新案件自己的核实依据')
  expect(screen.queryByText(recoveredMessage)).toBeNull()
})
