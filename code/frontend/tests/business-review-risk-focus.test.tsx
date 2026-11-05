import { App, ConfigProvider } from 'antd'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import BusinessReviewPanel from '@/views/task-object/BusinessReviewPanel'
import type { BusinessReviewRun } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

afterEach(cleanup)

it('focuses existing findings, preserves manual collapse and clears on run change without requests', async () => {
  const refresh = vi.fn()
  const changed = vi.fn()
  const run: BusinessReviewRun = {
    run_id: 1, status: 'needs_review', is_current: true, advisories: {},
    decision_model: { status: 'completed', threshold: .9 },
    findings: [{ ...syntheticFinding('pass'), finding_id: 'focus', rule_name: 'Focused rule',
      why: 'Focused content', reason: 'Focused content', requires_resolution: false, risk_level: 'high',
      c1_review: { status: 'needs_review', service_error: 'glm_review_failed' } }],
  }
  const panel = (review: BusinessReviewRun, focusFindingId?: string | null) => <ConfigProvider><App>
    <BusinessReviewPanel code="FOCUS" review={review} loading={false} canReview={false}
      focusFindingId={focusFindingId} onRefresh={refresh} onReviewChanged={changed} />
  </App></ConfigProvider>
  const view = render(panel(run))
  expect(screen.queryByText('高风险')).toBeNull()
  view.rerender(panel(run, 'focus'))
  expect(await screen.findByText('Focused content')).toBeTruthy()
  expect(document.getElementById('business-finding-focus')).toBeTruthy()
  expect(screen.queryByText(/来源层级/)).toBeNull()
  expect(screen.getByText('AI 执行失败，本项暂无完整结果')).toBeTruthy()
  expect(screen.getByText('查看执行说明')).toBeTruthy()
  const header = screen.getByText('Focused rule').closest('[role="button"]')!
  expect(header.getAttribute('aria-expanded')).toBe('true')
  fireEvent.click(header)
  expect(header.getAttribute('aria-expanded')).toBe('false')
  view.rerender(panel({ ...run, findings: [...run.findings] }, 'focus'))
  expect(header.getAttribute('aria-expanded')).toBe('false')
  view.rerender(panel({ ...run, run_id: 2 }, null))
  expect(header.getAttribute('aria-expanded')).toBe('false')
  expect(refresh).not.toHaveBeenCalled()
  expect(changed).not.toHaveBeenCalled()
})

it('expands asynchronously received high and medium risks while low, NA and unrated remain collapsed', async () => {
  const refresh = vi.fn(), changed = vi.fn()
  const run: BusinessReviewRun = {
    run_id: 3, status: 'needs_review', is_current: true, advisories: {},
    decision_model: { status: 'completed', threshold: .9 },
    findings: [
      { ...syntheticFinding('pass'), finding_id: 'high', rule_name: '实际高风险', risk_level: 'high', reason: '高风险具体结论' },
      { ...syntheticFinding('fail'), finding_id: 'medium', rule_name: '实际中风险', risk_level: 'medium', reason: '中风险具体结论' },
      { ...syntheticFinding('fail'), finding_id: 'low', rule_name: '实际低风险', risk_level: 'low' },
      { ...syntheticFinding('pass'), finding_id: 'unknown', rule_name: '风险缺失', risk_level: null },
      { ...syntheticFinding('not_applicable'), finding_id: 'na', rule_name: '实际不适用', risk_level: 'high' },
    ],
  }
  const panel = (review: BusinessReviewRun | null) => <ConfigProvider><App>
    <BusinessReviewPanel code="ASYNC" review={review} loading={false} canReview={false}
      onRefresh={refresh} onReviewChanged={changed} />
  </App></ConfigProvider>
  const view = render(panel(null))
  view.rerender(panel(run))
  const expanded = (name: string) => screen.getByText(name).closest('[role="button"]')?.getAttribute('aria-expanded')
  expect(expanded('实际高风险')).toBe('true')
  expect(expanded('实际中风险')).toBe('true')
  expect(expanded('实际低风险')).toBe('false')
  expect(expanded('风险缺失')).toBe('false')
  expect(expanded('实际不适用')).toBe('false')
  fireEvent.click(screen.getByText('风险缺失'))
  expect(await screen.findByText('本项风险尚未评定。')).toBeTruthy()
  expect(screen.getAllByText('高风险')).toHaveLength(1)
  expect(screen.getAllByText('不适用')).toHaveLength(1)
  expect(refresh).not.toHaveBeenCalled()
  expect(changed).not.toHaveBeenCalled()
})

