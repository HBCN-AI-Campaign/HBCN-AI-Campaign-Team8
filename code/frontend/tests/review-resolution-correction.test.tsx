import { useState } from 'react'
import { App, ConfigProvider } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import Panel from '@/views/task-object/BusinessReviewPanel'
import { api } from '@/api'
import type { BusinessReviewRun } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

vi.mock('@/api', () => ({ api: { resolveBusinessReview: vi.fn(), runBusinessReview: vi.fn(), businessReview: vi.fn() } }))
const changed = vi.fn()
const oldReason = '原有人工核实理由'
const newReason = '更正后的核实理由'
function run(reason = oldReason): BusinessReviewRun {
  return { run_id: 3, task_code: 'A', is_current: true, status: 'ready_for_approval', advisories: {},
    decision_model: { status: 'completed', threshold: .9 },
    findings: [{ ...syntheticFinding('needs_review', 'ONE'), risk_level: 'medium',
      resolution: { action: 'acknowledge', actor_id: 7, actor_name: '合成经办',
        recorded_at: '2026-11-12T00:00:00Z', reason } }] }
}
function Harness({ initial = run(), canReview = true }: { initial?: BusinessReviewRun; canReview?: boolean }) {
  const [review, setReview] = useState(initial)
  return <ConfigProvider theme={{ token: { motion: false } }}><App>
    <Panel code="A" review={review} loading={false} canReview={canReview} inline
      onRefresh={async () => review} onReviewChanged={next => { changed(next); setReview(next) }} />
  </App></ConfigProvider>
}
function open() { fireEvent.click(screen.getByRole('button', { name: /修改处置/ })) }
function edit(reason: string) {
  open()
  expect((screen.getByPlaceholderText('处置理由（可空）') as HTMLTextAreaElement).value).toBe(oldReason)
  fireEvent.change(screen.getByPlaceholderText('处置理由（可空）'), { target: { value: reason } })
}
function save() { fireEvent.click(screen.getByRole('button', { name: '保存处置' })) }
beforeEach(() => vi.resetAllMocks())
afterEach(cleanup)

it.each([newReason, ''])('BR002 updates an existing disposition reason without AI: %s', async reason => {
  const saved = run(reason)
  vi.mocked(api.resolveBusinessReview).mockResolvedValue(saved)
  render(<Harness />)
  edit(reason); save()
  await waitFor(() => expect(changed).toHaveBeenCalledExactlyOnceWith(saved))
  expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('A', 'ONE', 'acknowledge', reason)
  expect(screen.queryByPlaceholderText('处置理由（可空）')).toBeNull()
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  expect(api.businessReview).not.toHaveBeenCalled()
})

it('BR002 cancellation keeps the original record without a write', () => {
  render(<Harness />)
  edit(newReason)
  fireEvent.click(screen.getByRole('button', { name: /^取\s*消$/ }))
  expect(screen.queryByPlaceholderText('处置理由（可空）')).toBeNull()
  expect(screen.getByText(new RegExp(oldReason))).toBeTruthy()
  expect(api.resolveBusinessReview).not.toHaveBeenCalled()
})

it('BR002 keeps the existing exception action when correcting a fail finding', async () => {
  const initial = run()
  initial.findings[0].status = 'fail'
  initial.findings[0].risk_level = 'high'
  initial.findings[0].resolution!.action = 'approve_exception'
  const saved = { ...initial, findings: [{ ...initial.findings[0],
    resolution: { ...initial.findings[0].resolution!, reason: newReason } }] }
  vi.mocked(api.resolveBusinessReview).mockResolvedValue(saved)
  render(<Harness initial={initial} />)
  edit(newReason); save()
  await waitFor(() => expect(changed).toHaveBeenCalledExactlyOnceWith(saved))
  expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('A', 'ONE', 'approve_exception', newReason)
  expect(api.runBusinessReview).not.toHaveBeenCalled()
})

it.each(['old-record', 'read-failed'] as const)('BR002 preserves correction draft after response loss: %s', async outcome => {
  vi.mocked(api.resolveBusinessReview).mockRejectedValue(new Error('synthetic write response lost'))
  if (outcome === 'old-record') vi.mocked(api.businessReview).mockResolvedValue(run())
  else vi.mocked(api.businessReview).mockRejectedValue(new Error('synthetic read failure'))
  render(<Harness />)
  edit(newReason); save()
  await screen.findByText('处置修改结果未确认，新理由草稿已保留；请先核对服务端记录，勿重复提交。')
  expect((screen.getByPlaceholderText('处置理由（可空）') as HTMLTextAreaElement).value).toBe(newReason)
  expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('A', 'ONE', 'acknowledge', newReason)
  expect(api.businessReview).toHaveBeenCalledExactlyOnceWith('A', { silent: true })
  expect(changed).not.toHaveBeenCalled()
  expect(api.runBusinessReview).not.toHaveBeenCalled()
})

it.each(['read-only', 'stale', 'blocked'] as const)('BR002 keeps the correction action unavailable: %s', outcome => {
  const initial = run()
  if (outcome === 'stale') initial.is_current = false
  if (outcome === 'blocked') initial.findings[0].resolution_blocked_reason = '材料已修改，须先重新审核'
  render(<Harness initial={initial} canReview={outcome !== 'read-only'} />)
  expect(screen.queryByRole('button', { name: /修改处置/ })).toBeNull()
  expect(screen.getByText('已登记处置 · 查看记录')).toBeTruthy()
})
