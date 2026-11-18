import { App, ConfigProvider } from 'antd'
import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ReviewCollapse, ReviewDisclosure } from '@/views/task-object/ReviewDisclosure'
import BusinessReviewPanel from '@/views/task-object/BusinessReviewPanel'
import { syntheticFinding } from './fixtures/synthetic-review'
import type { BusinessReviewRun } from '@/types'

it('preserves explicit open/closed choices through risk changes and filtering, and initializes new items once', () => {
  const section = (ids: string[], defaults: string[], focusRequest = 0, focusedKey?: string) =>
    <ConfigProvider theme={{ token: { motion: false } }}><ReviewCollapse ready items={ids.map(key => ({ key, label: key, children: `Content ${key}` }))}
      defaults={defaults} focusedKey={focusedKey} focusRequest={focusRequest} /></ConfigProvider>
  const header = (id: string) => screen.getByText(id).closest('[role="button"]')!
  const view = render(section(['High', 'Low'], ['High']))
  fireEvent.click(header('High'))
  fireEvent.click(header('Low'))
  view.rerender(section(['High', 'Low', 'New'], ['Low', 'New']))
  expect(header('High').getAttribute('aria-expanded')).toBe('false')
  expect(header('Low').getAttribute('aria-expanded')).toBe('true')
  expect(header('New').getAttribute('aria-expanded')).toBe('true')
  view.rerender(section(['Low'], ['Low']))
  view.rerender(section(['High', 'Low', 'New'], ['High', 'New']))
  expect(header('High').getAttribute('aria-expanded')).toBe('false')
  expect(header('Low').getAttribute('aria-expanded')).toBe('true')
  view.rerender(section(['High', 'Low', 'New'], [], 1, 'High'))
  expect(header('High').getAttribute('aria-expanded')).toBe('true')
  fireEvent.click(header('High'))
  view.rerender(section(['High', 'Low', 'New'], ['High'], 1, 'High'))
  expect(header('High').getAttribute('aria-expanded')).toBe('false')
  view.rerender(section(['High', 'Low', 'New'], [], 2, 'High'))
  expect(header('High').getAttribute('aria-expanded')).toBe('true')
})

it('retains native subrule detail choices and DOM identity until an explicit focus request', () => {
  const panel = (initiallyOpen: boolean, focusRequest = 0) => <ReviewDisclosure initiallyOpen={initiallyOpen} focused focusRequest={focusRequest}>
    <summary>Subrule</summary><p>Saved details</p></ReviewDisclosure>
  const view = render(panel(true))
  const details = screen.getByText('Subrule').closest('details')!
  details.open = false
  fireEvent(details, new Event('toggle'))
  view.rerender(panel(true))
  expect(screen.getByText('Subrule').closest('details')).toBe(details)
  expect(details.open).toBe(false)
  view.rerender(panel(false, 1))
  expect(details.open).toBe(true)
})

it('keeps loaded review DOM, analysis choice and scroll container while a new batch is read', () => {
  const refresh = vi.fn(), changed = vi.fn()
  const run: BusinessReviewRun = { task_code: 'READ', run_id: 1, status: 'needs_review', is_current: true,
    advisories: {}, decision_model: { status: 'completed', threshold: .9 },
    findings: [{ ...syntheticFinding('needs_review', 'R01'), risk_level: 'medium', rule_name: 'Saved rule', reason: 'Saved conclusion' }] }
  const panel = (review: BusinessReviewRun, loading = false) => <ConfigProvider theme={{ token: { motion: false } }}><App>
    <div data-testid="reading-scroll" style={{ overflow: 'auto', height: 300 }}>
      <BusinessReviewPanel code="READ" review={review} loading={loading} canReview onRefresh={refresh} onReviewChanged={changed} />
    </div></App></ConfigProvider>
  const view = render(panel(run))
  const header = screen.getByText('Saved rule').closest('[role="button"]')!
  const content = document.getElementById('business-finding-R01')!
  const analysis = content.querySelector('details')!
  analysis.open = true
  fireEvent(analysis, new Event('toggle'))
  const scroller = screen.getByTestId('reading-scroll')
  scroller.scrollTop = 180
  view.rerender(panel(run, true))
  expect(screen.getByText('正在读取最新结果，当前内容为上次保存结果。')).toBeTruthy()
  expect(document.getElementById('business-finding-R01')).toBe(content)
  expect(analysis.open).toBe(true)
  expect((screen.getByRole('button', { name: /重新审核本项/ }) as HTMLButtonElement).disabled).toBe(true)
  view.rerender(panel({ ...run, run_id: 2, findings: [{ ...run.findings[0], risk_level: 'low', reason: 'Latest conclusion' }] }))
  expect(screen.getByText('Saved rule').closest('[role="button"]')).toBe(header)
  expect(header.getAttribute('aria-expanded')).toBe('true')
  expect(document.getElementById('business-finding-R01')).toBe(content)
  expect(content.querySelector('details')).toBe(analysis)
  expect(analysis.open).toBe(true)
  expect(scroller.scrollTop).toBe(180)
  expect(screen.getByText('Latest conclusion')).toBeTruthy()
  expect(screen.getByText('低风险')).toBeTruthy()
  expect(refresh).not.toHaveBeenCalled()
  expect(changed).not.toHaveBeenCalled()
})
