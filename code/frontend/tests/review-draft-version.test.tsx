import { act, renderHook, waitFor } from '@testing-library/react'
import type { MessageInstance } from 'antd/es/message/interface'
import { describe, expect, it, vi } from 'vitest'
import { useChecks } from '../src/views/task-object/hooks/useChecks'
import { reviewVersionKey } from '../src/views/task-object/reviewSnapshot'
import type { BusinessReviewRun, BusinessReviewVersion, TaskDetail } from '../src/types'
import { mailEml } from '../src/views/task-object/feedbackMail'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'

vi.mock('@/api', () => ({ api: {} }))
const detail = { task_code: 'SYNTHETIC', status: 'to_recheck', documents: [] } as unknown as TaskDetail
const message = {} as MessageInstance

function mount() {
  const hook = renderHook(({ run, loaded }: { run: BusinessReviewRun; loaded: boolean }) =>
    useChecks('SYNTHETIC', '合成审核员', message, 34, run.findings, run.is_current, reviewVersionKey(run), loaded),
  { initialProps: { run: syntheticRun, loaded: true } })
  act(() => hook.result.current.setDetail(detail))
  return hook
}

describe('mail draft follows the persisted review version', () => {
  it('keeps an edited draft bound to its generation version when only server metadata changes', async () => {
    const binding: BusinessReviewVersion = { schema: 'business-review-version/1', status: 'recorded',
      task_code: 'SYNTHETIC', run_id: 6, input_hash: 'a'.repeat(64), rule_snapshot_status: 'recorded',
      rule_snapshot_hash: 'b'.repeat(64), binding_hash: 'c'.repeat(64) }
    const hook = renderHook(({ version }: { version: BusinessReviewVersion | null }) =>
      useChecks('SYNTHETIC', 'Reviewer', message, 34, syntheticRun.findings, true,
        reviewVersionKey(syntheticRun), true, version), { initialProps: { version: binding } })
    act(() => hook.result.current.setDetail(detail))
    await waitFor(() => expect(hook.result.current.mail.reviewVersion).toEqual(binding))
    act(() => hook.result.current.setMail(previous => ({ ...previous, body: 'Manual draft' })))
    const next = { ...binding, rule_snapshot_hash: 'd'.repeat(64), binding_hash: 'e'.repeat(64) }
    hook.rerender({ version: next })
    expect(hook.result.current.mailStale).toBe(true)
    expect(hook.result.current.mail.body).toBe('Manual draft')
    expect(mailEml(hook.result.current.mail)).toContain(`X-HBCN-Review-Binding-Hash: ${binding.binding_hash}`)
    act(() => hook.result.current.genMail())
    expect(hook.result.current.mail.reviewVersion).toEqual(next)
    expect(hook.result.current.mailStale).toBe(false)
    hook.rerender({ version: null })
    await waitFor(() => expect(hook.result.current.mail.reviewVersion).toBeNull())
    expect(mailEml(hook.result.current.mail)).toContain('X-HBCN-Review-Binding-Hash: unknown')
  })
  it('also preserves text entered before the first review GET finishes', () => {
    const hook = renderHook(({ loaded }: { loaded: boolean }) =>
      useChecks('SYNTHETIC', '合成审核员', message, 34, syntheticRun.findings, true, reviewVersionKey(syntheticRun), loaded),
    { initialProps: { loaded: false } })
    act(() => {
      hook.result.current.setDetail(detail)
      hook.result.current.setMail(previous => ({ ...previous, body: '首次读取前的人工草稿' }))
    })
    hook.rerender({ loaded: true })
    expect(hook.result.current.mail.body).toBe('首次读取前的人工草稿')
    expect(hook.result.current.mailStale).toBe(true)
  })
  it('updates an untouched draft to the next run, preserving its recipient', async () => {
    const hook = mount()
    await waitFor(() => expect(hook.result.current.mail.body).toContain('当前理由 fail-0'))
    act(() => hook.result.current.setMail(previous => ({ ...previous, to: 'test@example.invalid' })))
    hook.rerender({ run: { ...syntheticRun, run_id: 46, findings: [syntheticFinding('needs_review', 'next')] }, loaded: true })
    await waitFor(() => expect(hook.result.current.mail.body).toContain('当前理由 next'))
    expect(hook.result.current.mail.body).not.toContain('当前理由 fail-0')
    expect(hook.result.current.mail.to).toBe('test@example.invalid')
    expect(hook.result.current.mailStale).toBe(false)
  })
  it('preserves manual text and marks it stale until explicit regeneration', async () => {
    const hook = mount()
    await waitFor(() => expect(hook.result.current.mail.body).toContain('当前理由 fail-0'))
    act(() => hook.result.current.setMail(previous => ({ ...previous, body: '人工编辑草稿' })))
    hook.rerender({ run: { ...syntheticRun, run_id: 46, findings: [syntheticFinding('needs_review', 'next')] }, loaded: true })
    expect(hook.result.current.mail.body).toBe('人工编辑草稿')
    expect(hook.result.current.mailStale).toBe(true)
    act(() => hook.result.current.genMail())
    expect(hook.result.current.mail.body).toContain('当前理由 next')
    expect(hook.result.current.mailStale).toBe(false)
  })
  it('does not generate while loading, then removes old conclusions when the version is stale', async () => {
    const hook = mount()
    await waitFor(() => expect(hook.result.current.mail.body).toContain('当前理由 fail-0'))
    hook.rerender({ run: { ...syntheticRun, is_current: false }, loaded: false })
    expect(hook.result.current.mailStale).toBe(true)
    hook.rerender({ run: { ...syntheticRun, is_current: false }, loaded: true })
    await waitFor(() => expect(hook.result.current.mail.body).toContain('no longer valid'))
    expect(hook.result.current.mail.body).not.toContain('当前理由 fail-0')
  })
})
