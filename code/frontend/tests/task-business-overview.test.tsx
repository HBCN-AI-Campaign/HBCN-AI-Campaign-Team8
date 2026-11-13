import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import TaskBusinessOverview, { type TaskBusinessOverviewProps } from '@/views/task-object/TaskBusinessOverview'
import type { BusinessReviewFinding, BusinessReviewRun, CheckResult, TaskDetail } from '@/types'
afterEach(cleanup)
const detail = { borrower: '任务主体', documents: [
  { id: 10, type_code: 'DRAWDOWN_INSTRUCTION', doc_code: 'DD', fields: { borrower: '提款主体', amount: '12000.50' } },
  { id: 20, type_code: 'COMMERCIAL_CONTRACT', doc_code: 'CC', fields: { buyer: '合同买方', amount: null } },
  { id: 30, type_code: 'PAYMENT_INSTRUCTION', doc_code: 'PI', fields: { amount: '含税金额待核实' } },
] } as TaskDetail
function props(overrides: Partial<TaskBusinessOverviewProps> = {}): TaskBusinessOverviewProps {
  return { detail, selectedDocumentId: 10, selectedField: null, review: null, checks: [], onSelectField: vi.fn(),
    onSelectDocument: vi.fn(), onViewDocument: vi.fn(), ...overrides }
}
it('switches material without retaining first drawdown values', () => {
  const view = render(<TaskBusinessOverview {...props()} />)
  view.rerender(<TaskBusinessOverview {...props({ selectedDocumentId: 20 })} />)
  expect(screen.getByText('合同买方')).toBeTruthy()
  expect(screen.queryByText('提款主体')).toBeNull()
  expect(screen.queryByText('支付明细')).toBeNull()
  expect(screen.getByText('未识别')).toBeTruthy()
})
it('retains exact highest risk and unrated findings, and emits field identity', () => {
  const findings = ['high', null].map(risk => ({ evidence: [], risk_level: risk,
    related_fields: [{ doc_id: 10, field_key: 'amount' }] })) as BusinessReviewFinding[]
  const review = { is_current: true, findings } as BusinessReviewRun
  const p = props({ review })
  const view = render(<TaskBusinessOverview {...p} />)
  const button = screen.getByRole('button', { name: /金额 12,000.50/ })
  expect(button.className).toContain('tbo-risk-high')
  expect(button.textContent).toBe('金额12,000.50')
  expect(button.getAttribute('title')).toContain('AI 高风险')
  fireEvent.click(button)
  expect(p.onSelectField).toHaveBeenCalledWith(detail.documents[0], 'amount', '金额')
  view.rerender(<TaskBusinessOverview {...p} review={{ ...review, is_current: false }} />)
  expect(screen.getByRole('button', { name: /金额 12,000.50/ }).className).toContain('tbo-risk-unrated')
})
it('selects payment documents and preserves nonnumeric amounts', () => {
  const p = props({ selectedDocumentId: null })
  render(<TaskBusinessOverview {...p} />)
  fireEvent.click(screen.getByRole('button', { name: 'PI' }))
  expect(p.onSelectDocument).toHaveBeenCalledWith(detail.documents[2])
  expect(screen.getByText('含税金额待核实')).toBeTruthy()
})
it('shows a rule baseline before AI grading and lets actual AI escalation take precedence', () => {
  const checks = [{ rule_id: 'R13S01', detail: [['amount', 10, '', { doc_id: 10, field_key: 'amount' }]] }] as CheckResult[]
  const p = props({ checks })
  const view = render(<TaskBusinessOverview {...p} />)
  const button = screen.getByRole('button', { name: /金额 12,000.50/ })
  expect(button.textContent).toBe('金额12,000.50')
  expect(button.getAttribute('title')).toContain('规则基准 中风险')
  expect(button.className).toContain('tbo-risk-medium')
  const review = { is_current: true, findings: [{ rule_id: 'R13S01', evidence: [], risk_level: 'high',
    related_fields: [{ doc_id: 10, field_key: 'amount' }] }] } as BusinessReviewRun
  view.rerender(<TaskBusinessOverview {...p} review={review} />)
  expect(button.textContent).toBe('金额12,000.50')
  expect(button.getAttribute('title')).toContain('AI 高风险')
  expect(button.className).toContain('tbo-risk-high')
})
it('summarizes material facts above review points without guessing unstated loan type', () => {
  const richDetail = { borrower: '任务主体', documents: [
    { id: 40, type_code: 'FACILITY_LETTER', doc_code: 'FL', fields: { facility_amount: '500000' } },
    { id: 10, type_code: 'DRAWDOWN_INSTRUCTION', doc_code: 'DD', fields: { amount: '12000.50', currency: 'USD', purpose: '支付货款' } },
    { id: 30, type_code: 'PAYMENT_INSTRUCTION', doc_code: 'PI', fields: { amount: '含税金额待核实', purpose: '采购设备' } },
  ] } as TaskDetail
  const p = props({ detail: richDetail, selectedDocumentId: null })
  const { container } = render(<TaskBusinessOverview {...p} />)
  const facts = container.querySelector('.tbo-facts') as HTMLElement
  const points = container.querySelector('.prs') as HTMLElement
  expect(facts).toBeTruthy()
  expect(points).toBeTruthy()
  expect(facts.compareDocumentPosition(points) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  // The unstated facility type stays 未写明 instead of an inferred label.
  expect(within(facts).getByRole('button', { name: /授信品种\s*未写明/ })).toBeTruthy()
  // Drawdown and payment purposes sit side by side, without a verdict on consistency.
  expect(within(facts).getByRole('button', { name: /用途\s*支付货款/ })).toBeTruthy()
  expect(within(facts).getByRole('button', { name: /用途\s*采购设备/ })).toBeTruthy()
  expect(screen.getByText('授信函/贷款合同 · FL')).toBeTruthy()
  expect(screen.getByText('提款指令 · DD')).toBeTruthy()
})
it('keeps the case fact summary to the full-case view only', () => {
  const { container } = render(<TaskBusinessOverview {...props()} />)
  expect(container.querySelector('.tbo-facts')).toBeNull()
})
