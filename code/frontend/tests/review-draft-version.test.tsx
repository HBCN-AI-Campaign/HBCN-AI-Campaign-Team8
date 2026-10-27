import { act, renderHook, waitFor } from '@testing-library/react'
import type { MessageInstance } from 'antd/es/message/interface'
import { describe, expect, it, vi } from 'vitest'
import { useChecks } from '../src/views/task-object/hooks/useChecks'
import { reviewVersionKey } from '../src/views/task-object/reviewSnapshot'
import type { BusinessReviewRun, TaskDetail } from '../src/types'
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
