import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Panel from '@/views/task-object/BusinessReviewPanel'
import { api } from '@/api'
import type { BusinessReviewRun } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'
vi.mock('@/api', () => ({ api: { runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn() } }))
afterEach(() => { cleanup(); vi.clearAllMocks() })
const review: BusinessReviewRun = {run_id: 3, is_current: true, status: 'needs_review',
  findings: [{ ...syntheticFinding('needs_review'), finding_id: 'ONE', risk_level: 'medium', requires_resolution: true }],
  decision_model: {status: 'completed', threshold: .9}, advisories: {}}
function mount(inline = true, current = true) {
  vi.mocked(api.runBusinessReview).mockResolvedValue(review)
  render(<App><Panel code="CASE" review={{...review, is_current: current}} loading={false} canReview inline={inline}
    onRefresh={vi.fn()} onReviewChanged={vi.fn()} /></App>)
}
it('shows actions without expanding a separate action section and submits the item note', async () => {
  mount()
  expect(screen.getByRole('button', {name: /确认已核实/})).toBeTruthy()
  const input = screen.getByRole('textbox', {name: '补充本项信息'})
  fireEvent.change(input, {target: {value: '请核对补充日历来源'}})
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', {name: /重新审核本项/}))
  await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledWith('CASE', undefined, ['ONE'],
    {supplemental_info: '请核对补充日历来源'}))
})
it('lets users explicitly choose affected or all review after saving changes', async () => {
  mount(false, false)
  expect(screen.getByText('材料已修改，原审核结果待更新。')).toBeTruthy()
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', {name: '全部重新审核'}))
  await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledWith('CASE', undefined, undefined, {review_mode: 'all'}))
})
