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
it('shows three saved summary items then more actions without repeating summary above all rules', () => {
  const onSelectFinding = vi.fn()
  const rows = Array.from({ length: 9 }, (_, i) => finding(`issue-${i}`, { transaction_scope: { payment_doc_id: 1 } }))
  const review = { run_id: 5, is_current: false, findings: rows,
    review_summary: { schema: 'business-review-summary/1', sections: [{ key: 'payment:1',
      items: rows.map(row => ({ key: row.finding_id, title: row.rule_name, reason: row.reason,
        actions: [], finding_ids: [row.finding_id], status: row.status, risk_level: null })), technical_count: 0 }] },
  } as unknown as BusinessReviewRun
  render(<PaymentReviewSummary documents={documents} review={review} checks={[]} selectedDocumentId={1}
    onViewDocument={vi.fn()} onSelectDocument={vi.fn()} onSelectFinding={onSelectFinding} />)
  expect(screen.getByRole('status').textContent).toContain('上次审核结果')
  const payment = screen.getByText('本笔审核要点 · P1').closest('article')!
  expect(payment.querySelector('.prs-notices')?.textContent).toContain('issue-2')
  expect(payment.querySelector('.prs-notices')?.textContent).not.toContain('issue-3')
  fireEvent.click(screen.getByText('另 6 项待办，展开查看'))
  expect(payment.querySelector('.prs-details')?.hasAttribute('open')).toBe(false)
  expect(payment.querySelector('.prs-notices')?.textContent).toContain('issue-8')
  expect(payment.querySelector('.prs-full-notices')).toBeNull()
  fireEvent.click(screen.getByText('issue-8', { selector: '.prs-finding > summary > span' }))
  fireEvent.click(screen.getAllByText('查看完整比对与处置')[8])
  expect(onSelectFinding).toHaveBeenCalledWith('issue-8')
})
it('consumes backend business summary and real risk, leaving passed reminders in details', () => {
  const rows = [finding('passed', { status: 'pass', reason: '通过结论不铺首屏' }),
    finding('na', { status: 'not_applicable' }),
    finding('reminder', { status: 'pass', reason: '另一个通过结论', reminder: ['请保留原始说明'] }),
    finding('pending'), finding('failed', { status: 'fail' })]
  const review = { is_current: true, findings: rows, review_summary: { schema: 'business-review-summary/1',
    sections: [{ key: 'general', technical_count: 0, items: [
      { key: 'failed', title: 'failed', reason: '需核实 failed', status: 'fail', risk_level: 'high', actions: [] },
      { key: 'pending', title: 'pending', reason: '需核实 pending', status: 'needs_review', risk_level: null, actions: [] },
    ] }] } } as unknown as BusinessReviewRun
  render(<PaymentReviewSummary documents={[]} review={review}
    checks={[]} selectedDocumentId={null} onViewDocument={vi.fn()} onSelectDocument={vi.fn()} />)
  const comment = document.querySelector('.prs-notices')!.textContent!
  expect(comment.indexOf('failed')).toBeLessThan(comment.indexOf('pending'))
  expect(comment).not.toContain('请保留原始说明')
  expect(comment).toContain('高风险')
  expect(comment).not.toContain('通过结论')
  expect(document.querySelectorAll('.prs-finding')).toHaveLength(5)
})
