import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { BusinessReviewFinding, BusinessReviewRun, DocumentOut } from '@/types'
import PaymentReviewSummary, { partitionReview } from '@/views/task-object/PaymentReviewSummary'

afterEach(cleanup)
const documents = [{ id: 1, doc_code: 'P1', type_code: 'PAYMENT_INSTRUCTION' },
  { id: 2, doc_code: 'P2', type_code: 'PAYMENT_INSTRUCTION' }] as DocumentOut[]
function finding(id: string, extra: Record<string, unknown> = {}) {
  return { finding_id: id, rule_id: id, rule_name: id, dimension: 'A', status: 'needs_review',
    reason: `需核实 ${id}`, evidence: [], ...extra } as BusinessReviewFinding
}
it('keeps every instance exactly once, with compliance and ambiguous aggregates case-wide', () => {
  const rows = [finding('scoped', { transaction_scope: { payment_doc_id: 2 } }),
    finding('single', { related_fields: [{ doc_id: 1, field_key: 'amount' }] }),
    finding('aggregate', { related_fields: [{ doc_id: 1, field_key: 'amount' }, { doc_id: 2, field_key: 'amount' }] }),
    finding('compliance', { dimension: 'E', transaction_scope: { payment_doc_id: 1 } }),
    finding('orphan', { transaction_scope: { payment_doc_id: 99 } })]
  const result = partitionReview(rows, documents)
  expect(result.byPayment.get(1)?.map(row => row.finding_id)).toEqual(['single'])
  expect(result.byPayment.get(2)?.map(row => row.finding_id)).toEqual(['scoped'])
  expect(result.compliance.map(row => row.finding_id)).toEqual(['compliance'])
  expect(result.general.map(row => row.finding_id)).toEqual(['aggregate', 'orphan'])
  expect([...result.byPayment.values()].flat().length + result.general.length + result.compliance.length).toBe(rows.length)
})
it('shows three notices then expands the complete list and all existing findings', () => {
  const onSelectFinding = vi.fn()
  const rows = Array.from({ length: 9 }, (_, i) => finding(`issue-${i}`, { transaction_scope: { payment_doc_id: 1 } }))
  const review = { run_id: 5, is_current: false, findings: rows } as BusinessReviewRun
  render(<PaymentReviewSummary documents={documents} review={review} checks={[]} selectedDocumentId={1}
    onViewDocument={vi.fn()} onSelectDocument={vi.fn()} onSelectFinding={onSelectFinding} />)
  expect(screen.getByRole('status').textContent).toContain('上次审核结果')
  const payment = screen.getByText('本笔审核要点 · P1').closest('article')!
  expect(payment.querySelector('.prs-comment')?.textContent).toContain('issue-2')
  expect(payment.querySelector('.prs-comment')?.textContent).not.toContain('issue-3')
  fireEvent.click(screen.getByText('另 6 项，展开完整要点与全部规则'))
  expect(payment.querySelector('.prs-details')?.hasAttribute('open')).toBe(true)
  expect(payment.querySelector('.prs-full-notices')?.textContent).toContain('issue-8')
  fireEvent.click(screen.getByText('issue-8', { selector: '.prs-finding > summary > span' }))
  fireEvent.click(screen.getAllByText('查看完整比对与处置')[8])
  expect(onSelectFinding).toHaveBeenCalledWith('issue-8')
})
it('prioritizes failures, then unresolved results, then reminders without repeating passed conclusions', () => {
  const rows = [finding('passed', { status: 'pass', reason: '通过结论不铺首屏' }),
    finding('na', { status: 'not_applicable' }),
    finding('reminder', { status: 'pass', reason: '另一个通过结论', reminder: ['请保留原始说明'] }),
    finding('pending'), finding('failed', { status: 'fail' })]
  render(<PaymentReviewSummary documents={[]} review={{ is_current: true, findings: rows } as BusinessReviewRun}
    checks={[]} selectedDocumentId={null} onViewDocument={vi.fn()} onSelectDocument={vi.fn()} />)
  const comment = document.querySelector('.prs-comment')!.textContent!
  expect(comment.indexOf('failed')).toBeLessThan(comment.indexOf('pending'))
  expect(comment.indexOf('pending')).toBeLessThan(comment.indexOf('reminder'))
  expect(comment).toContain('请保留原始说明')
  expect(comment).not.toContain('通过结论')
  expect(document.querySelectorAll('.prs-finding')).toHaveLength(5)
})
