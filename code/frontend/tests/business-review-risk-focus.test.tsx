import { App, ConfigProvider } from 'antd'
import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import BusinessReviewPanel from '@/views/task-object/BusinessReviewPanel'
import type { BusinessReviewRun } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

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
  expect(screen.getByText('风险待判定')).toBeTruthy()
  view.rerender(panel(run, 'focus'))
  expect(await screen.findByText('Focused content')).toBeTruthy()
  expect(document.getElementById('business-finding-focus')).toBeTruthy()
  expect(screen.queryByText(/来源层级/)).toBeNull()
  expect(screen.getByText('审核过程')).toBeTruthy()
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

