import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import TaskBusinessOverview, { type TaskBusinessOverviewProps } from '@/views/task-object/TaskBusinessOverview'
import type { BusinessReviewFinding, BusinessReviewRun, CheckResult, TaskDetail } from '@/types'
afterEach(cleanup)
it('shows only the overview heading without a redundant case-wide label', () => {
  render(<TaskBusinessOverview {...props({ selectedDocumentId: null })} />)
  const header = document.querySelector('.tbo-heading')!
  expect(header.textContent).toBe('概览')
  expect(header.querySelector('button')).toBeNull()
})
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
  fireEvent.click(screen.getByText('字段关联追溯 · 识别值与关联检查'))
  const button = screen.getByRole('button', { name: /金额 12,000.50/ })
  expect(button.className).toContain('tbo-risk-high')
  expect(button.textContent).toBe('金额12,000.50')
  expect(button.getAttribute('title')).toContain('AI 高风险')
  fireEvent.click(button)
  expect(p.onSelectField).toHaveBeenCalledWith(detail.documents[0], 'amount', '金额')
  view.rerender(<TaskBusinessOverview {...p} review={{ ...review, is_current: false }} />)
  expect(screen.getByRole('button', { name: /金额 12,000.50/ }).className).toContain('tbo-risk-unrated')
})
it('preserves selected payment fields in the collapsed trace', () => {
  const p = props({ selectedDocumentId: 30 })
  render(<TaskBusinessOverview {...p} />)
  fireEvent.click(screen.getByText('字段关联追溯 · 识别值与关联检查'))
  expect(screen.getByText('含税金额待核实')).toBeTruthy()
})
it('shows a rule baseline before AI grading and lets actual AI escalation take precedence', () => {
  const checks = [{ rule_id: 'R13S01', detail: [['amount', 10, '', { doc_id: 10, field_key: 'amount' }]] }] as CheckResult[]
  const p = props({ checks })
  const view = render(<TaskBusinessOverview {...p} />)
  fireEvent.click(screen.getByText('字段关联追溯 · 识别值与关联检查'))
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

it('removes the old business field overview while keeping review actions and field evidence', () => {
  const fol = { id: 40, type_code: 'FACILITY_LETTER', doc_code: 'FOL', pdf_file: 'fol.pdf', fields: {
    facility_amount: '60000000', allowed_currencies: ['CNY', 'USD'], purpose: '营运资金',
  } }
  const p = props({ detail: { ...detail, documents: [...detail.documents, fol] } as TaskDetail,
    selectedDocumentId: 40, onSelectFindings: vi.fn(), onExport: vi.fn(), onRefresh: vi.fn() })
  render(<TaskBusinessOverview {...p} />)
  expect(screen.queryByRole('region', { name: '业务概况' })).toBeNull()
  expect(screen.queryByRole('table')).toBeNull()
  const trace = screen.getByText('字段关联追溯 · 识别值与关联检查').closest('details')!
  expect(trace.open).toBe(false)
  expect(trace.contains(screen.getByRole('button', { name: /授信额度/ }))).toBe(true)
  expect(screen.getByRole('button', { name: '导出明细' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  expect(p.onSelectFindings).toHaveBeenCalledWith([])
  fireEvent.click(screen.getByRole('button', { name: '查看原件' }))
  expect(p.onViewDocument).toHaveBeenCalledWith(40)
  fireEvent.click(screen.getByText('字段关联追溯 · 识别值与关联检查'))
  fireEvent.click(screen.getByRole('button', { name: /授信额度 60,000,000/ }))
  expect(p.onSelectField).toHaveBeenCalledWith(fol, 'facility_amount', '授信额度')
  expect(screen.getByRole('button', { name: /允许币种 CNY \/ USD/ })).toBeTruthy()
})
