import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import TaskBusinessOverview, { type TaskBusinessOverviewProps } from '@/views/task-object/TaskBusinessOverview'
import type { TaskDetail } from '@/types'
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
it('removes the old business field overview while keeping review actions and the original document', () => {
  const fol = { id: 40, type_code: 'FACILITY_LETTER', doc_code: 'FOL', pdf_file: 'fol.pdf', fields: {
    facility_amount: '60000000', allowed_currencies: ['CNY', 'USD'], purpose: '营运资金',
  } }
  const p = props({ detail: { ...detail, documents: [...detail.documents, fol] } as TaskDetail,
    selectedDocumentId: 40, onSelectFindings: vi.fn(), onExport: vi.fn(), onRefresh: vi.fn() })
  render(<TaskBusinessOverview {...p} />)
  expect(screen.queryByRole('region', { name: '业务概况' })).toBeNull()
  expect(screen.queryByRole('table')).toBeNull()
  expect(screen.queryByText('字段关联追溯 · 识别值与关联检查')).toBeNull()
  expect(screen.queryByRole('button', { name: /授信额度/ })).toBeNull()
  expect(screen.getByRole('button', { name: '导出明细' })).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  expect(p.onSelectFindings).toHaveBeenCalledWith([])
  fireEvent.click(screen.getByRole('button', { name: '查看原件' }))
  expect(p.onViewDocument).toHaveBeenCalledWith(40)
})
