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
it('shows payment findings with corresponding detail targets and a deep-thinking shortcut', () => {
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
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  expect(onSelectFindings).toHaveBeenLastCalledWith([])
})
it('explains each review section from available payment facts and marks missing facts', () => {
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 } }), finding('b', { dimension: 'E' })]
  const localDocuments = documents.map(document => ({ ...document, fields: { ...document.fields } }))
  const [first, second] = localDocuments
  first.fields = { remitter_name: '付款方 A', payee: '收款方 B', amount: '1200', currency: 'USD', purpose: '' }
  second.fields = {}
  const review = { ...summaryReview(rows), review_summary: { sections: [
    { key: 'payment:1', technical_count: 0, items: [{ key: 'a', title: 'a', reason: '需核实 a', finding_ids: ['a'], status: 'needs_review' }] },
    { key: 'payment:2', technical_count: 0, items: [{ key: 'b', title: 'b', reason: '需核实 b', finding_ids: ['b'], status: 'needs_review' }] },
    { key: 'compliance', technical_count: 0, items: [{ key: 'c', title: 'c', reason: '需核实 c', finding_ids: ['b'], status: 'needs_review' }] },
  ] } } as unknown as BusinessReviewRun
  render(<PaymentReviewSummary documents={localDocuments} review={review} selectedDocumentId={null} />)
  expect(screen.getByText(/付款人 付款方 A；收款人 收款方 B；金额\/币种 USD 1200；用途 未识别/)).toBeTruthy()
  expect(screen.getByText(/第2笔支付指令（P2）.*付款人 未提供；收款人 未提供；金额\/币种 未提供；用途 未提供/)).toBeTruthy()
  expect(screen.getByText(/本板块审核全案合规与制裁相关规则/)).toBeTruthy()
  expect(screen.getAllByText('需核实 a')).toHaveLength(1)
})
it('places the section explanation after its heading and before the detailed points', () => {
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 } })]
  const localDocuments = documents.map(document => ({ ...document, fields: { ...document.fields } }))
  localDocuments[0].fields = { remitter_name: '付款方 A', payee: '收款方 B', amount: '1200', currency: 'USD', purpose: '货款' }
  render(<PaymentReviewSummary documents={localDocuments} review={summaryReview(rows)} selectedDocumentId={null} />)
  const group = screen.getByRole('button', { name: /第1笔支付/ })
  const heading = group.querySelector('.prs-group-heading')
  const description = group.querySelector('.prs-group-description')
  const detailShortcut = group.querySelectorAll('.prs-brief-scope')[1]
  expect(heading).toBeTruthy()
  expect(description).toBeTruthy()
  expect(detailShortcut).toBeTruthy()
  expect(heading!.compareDocumentPosition(description!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(description!.compareDocumentPosition(detailShortcut!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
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
  expect(Array.from(visiblePoints).map(point => point.textContent).join('\n')).toContain(rows[0].reason)
  const detail = document.querySelector('.prs-other-points') as HTMLDetailsElement
  expect(detail.open).toBe(false)
  expect(detail.textContent).toContain(rows[4].reason)
  expect(detail.textContent).not.toContain(rows[0].reason)
  const firstVisiblePoint = Array.from(document.querySelectorAll('.prs-summary-point'))
    .find(button => button.textContent?.includes('具体问题0'))
  expect(firstVisiblePoint).toBeTruthy()
  fireEvent.click(firstVisiblePoint!)
  expect(onSelectFindings).toHaveBeenCalledWith(['long-0'])
})
