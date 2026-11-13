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
function summaryReview(rows: BusinessReviewFinding[], current = true) {
  return { run_id: 5, is_current: current, findings: rows, review_summary: {
    sections: [1, 2].map(id => ({ key: `payment:${id}`, technical_count: 0,
      items: rows.filter(row => (row as BusinessReviewFinding & { transaction_scope?: { payment_doc_id: number } }).transaction_scope?.payment_doc_id === id)
        .map(row => ({ key: row.finding_id, title: row.rule_name, summary: row.reason,
          finding_ids: [row.finding_id], status: row.status })) })),
  } } as unknown as BusinessReviewRun
}
it('shows one source paragraph per payment with corresponding detail targets and the current deep-thinking shortcut', () => {
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 }, status: 'pass', risk_level: 'high' }),
    finding('b', { transaction_scope: { payment_doc_id: 1 } }),
    finding('c', { transaction_scope: { payment_doc_id: 2 } })]
  const onSelectFindings = vi.fn()
  render(<PaymentReviewSummary documents={documents} review={summaryReview(rows)} selectedDocumentId={null} onSelectFindings={onSelectFindings} />)
  expect(document.querySelectorAll('.prs-brief-list > li')).toHaveLength(2)
  const first = screen.getByRole('button', { name: /第1笔支付/ })
  expect(first.textContent).toContain('高风险')
  expect(first.textContent).not.toContain('需核实 c')
  fireEvent.click(first)
  expect(onSelectFindings).toHaveBeenLastCalledWith(['a', 'b'])
  const pointA = screen.getByRole('button', { name: /需核实 a/ })
  expect(pointA.textContent).toContain('高风险')
  fireEvent.click(pointA)
  expect(onSelectFindings).toHaveBeenLastCalledWith(['a'])
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  expect(onSelectFindings).toHaveBeenLastCalledWith([])
})
it('uses actual server associations when selecting a supporting material', () => {
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 } }),
    finding('b', { transaction_scope: { payment_doc_id: 2 } })]
  render(<PaymentReviewSummary documents={[...documents, { id: 3, type_code: 'PROFORMA_INVOICE' } as DocumentOut]}
    review={summaryReview(rows)} selectedDocumentId={3} paymentMaterialIds={new Map([[1, [3]], [2, []]])} />)
  expect(screen.getByRole('button', { name: /第1笔支付/ })).toBeTruthy()
  expect(screen.queryByRole('button', { name: /第2笔支付/ })).toBeNull()
})
it('does not assign a current risk to an old result or an AI execution failure', () => {
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 }, risk_level: 'high',
    c1_review: { status: 'needs_review', service_error: 'real failure' } })]
  const { rerender } = render(<PaymentReviewSummary documents={documents} review={summaryReview(rows)} selectedDocumentId={null} />)
  expect(document.querySelector('.prs-risk')).toBeNull()
  rerender(<PaymentReviewSummary documents={documents} review={summaryReview(rows, false)} selectedDocumentId={null} />)
  expect(document.querySelector('.prs-risk')).toBeNull()
  expect(screen.getByRole('status').textContent).toContain('上次审核结果')
})
it('retains incomplete execution without declaring the review clean', () => {
  const review = { is_current: true, findings: [finding('a')], review_summary: {
    sections: [{ key: 'general', technical_count: 1, items: [] }],
  } } as unknown as BusinessReviewRun
  render(<PaymentReviewSummary documents={[]} review={review} selectedDocumentId={null} />)
  expect(screen.getByRole('status').textContent).toContain('部分检查尚未完成')
  expect(screen.queryByText(/未列出业务异常/)).toBeNull()
})
it('keeps long payment issues compact while preserving every full point and target', () => {
  const rows = Array.from({ length: 6 }, (_, index) => finding(`long-${index}`, {
    transaction_scope: { payment_doc_id: 1 }, status: 'needs_review', risk_level: index === 5 ? 'high' : 'medium',
    reason: `具体问题${index}：${'真实业务结论'.repeat(40)}`,
  }))
  rows[4].risk_level = 'low'
  const onSelectFindings = vi.fn()
  render(<PaymentReviewSummary documents={documents} review={summaryReview(rows)} selectedDocumentId={null} onSelectFindings={onSelectFindings} />)
  const link = screen.getByRole('button', { name: /第1笔支付/ })
  expect(link.textContent).not.toContain('具体问题')
  const visiblePoints = document.querySelectorAll('.prs-summary-point')
  expect(visiblePoints).toHaveLength(5)
  for (const row of rows.filter(row => row.risk_level !== 'low')) {
    expect(screen.getByRole('button', { name: new RegExp(`具体问题${row.finding_id.split('-')[1]}`) }).textContent).toContain(row.reason)
  }
  const detail = document.querySelector('.prs-other-points') as HTMLDetailsElement
  expect(detail.open).toBe(false)
  expect(detail.textContent).toContain(rows[4].reason)
  expect(detail.textContent).not.toContain(rows[0].reason)
  fireEvent.click(link)
  expect(onSelectFindings).toHaveBeenCalledWith(rows.map(row => row.finding_id))
})
