import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Panel from '@/views/task-object/BusinessReviewPanel'
import { api } from '@/api'
import type { BusinessReviewRun } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

vi.mock('@/api', () => ({ api: { runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn() } }))
afterEach(() => { cleanup(); vi.clearAllMocks() })

function mount(technical: boolean) {
  const why = technical ? 'invalid_items:SYNTHETIC__payment:PI-TEST' : '合同主体仍需核实'
  const finding = { ...syntheticFinding('needs_review', 'ONE'), risk_level: 'medium' as const,
    why, reason: why, suggestion: '',
    ...(technical ? { c1_review: { status: 'needs_review' as const, service_error: 'invalid_sdk_item' } } : {}) }
  const review: BusinessReviewRun = { run_id: 3, is_current: true, status: 'needs_review',
    findings: [finding], decision_model: { status: 'completed', threshold: .9 }, advisories: {} }
  vi.mocked(api.resolveBusinessReview).mockResolvedValue(review)
  render(<App><Panel code="CASE" review={review} loading={false} canReview inline
    onRefresh={vi.fn()} onReviewChanged={vi.fn()} /></App>)
  fireEvent.click(screen.getByRole('button', { name: /确认已核实/ }))
  return why
}

it('keeps an incomplete AI result understandable in the manual review editor and preserves the save action', async () => {
  const raw = mount(true)
  expect(screen.getByText('确认人工核实')).toBeTruthy()
  expect(screen.queryByText(new RegExp(raw))).toBeNull()
  expect(screen.getAllByText(/AI 返回的结果不完整，请重新审核本项。/).length).toBeGreaterThan(0)
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  fireEvent.change(screen.getByPlaceholderText('处置理由（可空）'), { target: { value: '已按原件人工核实' } })
  fireEvent.click(screen.getByRole('button', { name: '保存处置' }))
  await waitFor(() => expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith(
    'CASE', 'ONE', 'acknowledge', '已按原件人工核实'))
})

it('preserves the business reason for an ordinary unresolved finding', () => {
  mount(false)
  expect(screen.getByText('合成规则 ONE：合同主体仍需核实')).toBeTruthy()
  expect(api.resolveBusinessReview).not.toHaveBeenCalled()
})
