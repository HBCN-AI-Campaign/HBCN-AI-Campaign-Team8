import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import type { BusinessReviewFinding, FieldSource } from '@/types'
import BusinessReviewPanel from '@/views/task-object/BusinessReviewPanel'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'

const { api } = vi.hoisted(() => ({ api: { runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn() } }))
vi.mock('@/api', () => ({ api }))
afterEach(() => { cleanup(); vi.clearAllMocks() })

function mount(finding: BusinessReviewFinding, hasComparisonTable = false) {
  const onLocate = vi.fn()
  const view = render(<ConfigProvider theme={{ token: { motion: false } }}><App><BusinessReviewPanel
    code="ISOLATED-DISPLAY" review={{ ...syntheticRun, findings: [finding] }} loading={false}
    focusFindingId={finding.finding_id} onRefresh={vi.fn()} canReview hasComparisonTable={hasComparisonTable}
    onLocate={onLocate} onReviewChanged={vi.fn()} /></App></ConfigProvider>)
  return { ...view, onLocate }
}

it.each([
  ['pass', 'low', '低风险'], ['fail', 'high', '高风险'], ['needs_review', 'medium', '中风险'],
] as const)('shows only the actual risk badge for %s and retains the concrete conclusion', async (status, risk, label) => {
  const { container } = mount({ ...syntheticFinding(status), risk_level: risk, reason: `唯一结论-${status}` })
  const badge = container.querySelector('.ant-collapse-header .ant-tag')!
  expect(badge.textContent).toBe(label)
  expect(await screen.findByText(`唯一结论-${status}`)).toBeTruthy()
  expect(screen.getAllByText(`唯一结论-${status}`)).toHaveLength(1)
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  expect(api.resolveBusinessReview).not.toHaveBeenCalled()
})

it('maps the business conclusion independently of a missing risk baseline', () => {
  const { container } = mount({ ...syntheticFinding('fail'), rule_id: 'R11S02', risk_level: null })
  expect(container.querySelector('.ant-collapse-header .ant-tag')!.textContent).toBe('高风险')
})

it('keeps comparison values and the original link in a table while collapsing extra explanations', async () => {
  const source: FieldSource = { doc_id: 8, doc_code: 'PI1', type_code: 'PAYMENT_INSTRUCTION', field_key: 'date',
    pdf_file: 'uploads/isolated-test/payment.pdf', page: 2, bbox: [0.1, 0.2, 0.4, 0.3] }
  const { container, onLocate } = mount({ ...syntheticFinding('needs_review'), reason: '日期需要核实',
    why: '日期需要核实', risk_reason: '风险的详细解释', reminder: ['人工提醒'], suggestion: '旧处理建议',
    evidence_refs: [{ ...source, text: '扣款日期：2026-10-12', verification_status: 'verified',
      location_verification_status: 'unverified', extractor: 'internal-resolver' }],
  } as BusinessReviewFinding)
  const value = await screen.findByText(/扣款日期：2026-10-12/)
  const table = value.closest('table')!
  expect(table).toBeTruthy()
  expect(table.textContent).not.toMatch(/verification_status|location_verification_status|extractor|internal-resolver|doc_id|field_key/)
  expect(table.textContent).not.toMatch(/(?:^|；)text[：:]/)
  const originals = screen.getAllByRole('button', { name: '看原文' })
  expect(originals).toHaveLength(1)
  expect(originals[0].closest('table')).toBe(table)
  fireEvent.click(originals[0])
  expect(onLocate).toHaveBeenCalledWith(expect.objectContaining(source))
  const details = screen.getByText('完整分析与提醒').closest('details')!
  expect(details.open).toBe(false)
  for (const text of ['风险的详细解释', '人工提醒', '旧处理建议']) {
    expect(within(details).getByText(text)).toBeTruthy()
  }
  expect(container.querySelectorAll('.review-finding-conclusion')).toHaveLength(1)
  expect(screen.queryByRole('textbox')).toBeNull()
  const disposition = screen.getByText('处置与记录').closest('details')!
  expect(disposition.open).toBe(false)
  expect(screen.getByRole('button', { name: /确认已核实/ }).closest('details')).toBe(disposition)
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  expect(api.resolveBusinessReview).not.toHaveBeenCalled()
})

it('keeps supplemental evidence collapsed when the rule already has a comparison table', () => {
  const source: FieldSource = { doc_id: 8, doc_code: 'PI1', field_key: 'date', pdf_file: 'uploads/isolated-test/payment.pdf', page: 2 }
  const { container } = mount({ ...syntheticFinding('pass'), evidence: [['日期', '离线比较值', '', source]] }, true)
  const supplemental = container.querySelector('.review-evidence-table')!.closest('details')!
  expect(supplemental.open).toBe(false)
  expect(screen.getByRole('button', { name: '看原文' }).closest('table')).toBeTruthy()
})

it('opens high and medium findings that arrive after an empty result with the same run ID', async () => {
  const rows = [syntheticFinding('pass', 'low'), syntheticFinding('needs_review', 'medium'), syntheticFinding('fail', 'high')]
  const props = { code: 'LATE-RESULT', loading: false, onRefresh: vi.fn(), canReview: false, onReviewChanged: vi.fn() }
  const wrap = (findings: BusinessReviewFinding[]) => <ConfigProvider theme={{ token: { motion: false } }}><App>
    <BusinessReviewPanel {...props} review={{ ...syntheticRun, findings }} /></App></ConfigProvider>
  const view = render(wrap([]))
  view.rerender(wrap(rows))
  for (const row of rows) {
    const header = (await screen.findByText(row.rule_name)).closest('.ant-collapse-header')!
    expect(header.getAttribute('aria-expanded')).toBe(row.status === 'pass' ? 'false' : 'true')
  }
})
