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
it('retains the last notice beyond a short list and opens existing findings without inventing a new review', () => {
  const onSelectFinding = vi.fn()
  const rows = Array.from({ length: 9 }, (_, i) => finding(`issue-${i}`, { transaction_scope: { payment_doc_id: 1 } }))
  const review = { run_id: 5, is_current: false, findings: rows } as BusinessReviewRun
  render(<PaymentReviewSummary documents={documents} review={review} checks={[]} selectedDocumentId={1}
    onViewDocument={vi.fn()} onSelectDocument={vi.fn()} onSelectFinding={onSelectFinding} />)
  expect(screen.getByRole('status').textContent).toContain('上次审核结果')
  const payment = screen.getByText('本笔审核要点 · P1').closest('article')!
  expect(payment.querySelector('.prs-comment')?.textContent).toContain('issue-8')
  fireEvent.click(payment.querySelector('.prs-details > summary')!)
  fireEvent.click(screen.getByText('issue-8', { selector: '.prs-finding > summary > span' }))
  fireEvent.click(screen.getAllByText('查看完整比对与处置')[8])
  expect(onSelectFinding).toHaveBeenCalledWith('issue-8')
})
