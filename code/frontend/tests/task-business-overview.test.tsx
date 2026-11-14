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
it('keeps FOL fields in trace when they are not part of the drawdown overview', () => {
  const fol = { id: 40, type_code: 'FACILITY_LETTER', doc_code: 'FOL', fields: { amount: '授信金额原值', purpose: '授信用途原文' } }
  const p = props({ detail: { ...detail, documents: [...detail.documents, fol] } as TaskDetail, selectedDocumentId: 40 })
  render(<TaskBusinessOverview {...p} />)
  fireEvent.click(screen.getByText('字段关联追溯 · 识别值与关联检查'))
  const amount = screen.getByRole('button', { name: /金额 授信金额原值/ })
  expect(screen.getByRole('button', { name: /用途 授信用途原文/ })).toBeTruthy()
  fireEvent.click(amount)
  expect(p.onSelectField).toHaveBeenCalledWith(fol, 'amount', '金额')
})
it('retains exact highest risk and unrated findings, and emits field identity', () => {
  const findings = ['high', null].map((risk, index) => ({ finding_id: `F${index}`, rule_id: `R0${index}`,
    rule_name: `规则 ${index}`, dimension: 'A', status: 'needs_review', evidence: [], risk_level: risk,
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

it('adds only recognized registry facility facts to the existing full-case overview', () => {
  const fol = { id: 40, type_code: 'FACILITY_LETTER', doc_code: 'FOL', fields: {
    borrower: '例示借款人', facility: '循环贷款', facility_amount: '60000000',
    allowed_currencies: ['CNY', 'USD'], utilization_currency: 'CNY或USD', purpose: '营运资金',
    currency: 'SHOULD_NOT_APPEAR',
  } }
  const p = props({ detail: { ...detail, documents: [...detail.documents, fol] } as TaskDetail,
    selectedDocumentId: null, onSelectFindings: vi.fn(), onExport: vi.fn(), onRefresh: vi.fn() })
  render(<TaskBusinessOverview {...p} />)

  const overview = screen.getByRole('region', { name: '业务概况' })
  expect(within(overview).getByRole('button', { name: /授信额度\s*60,000,000/ })).toBeTruthy()
  expect(within(overview).getByRole('button', { name: /允许币种\s*CNY \/ USD/ })).toBeTruthy()
  expect(within(overview).getByRole('button', { name: /授信品种\s*循环贷款/ })).toBeTruthy()
  expect(within(overview).queryByRole('button', { name: /授信期限/ })).toBeNull()
  expect(screen.queryByText('SHOULD_NOT_APPEAR')).toBeNull()
  expect(screen.getByRole('button', { name: '导出明细' })).toBeTruthy()
  expect(screen.getByRole('button', { name: '刷新' })).toBeTruthy()
  fireEvent.click(within(overview).getByRole('button', { name: /授信额度/ }))
  expect(p.onSelectField).toHaveBeenCalledWith(fol, 'facility_amount', '授信额度')
})
