import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { BusinessReviewFinding, BusinessReviewRun, DocumentOut } from '@/types'
import PaymentReviewSummary, { partitionReview } from '@/views/task-object/PaymentReviewSummary'

afterEach(cleanup)
it('keeps reading order across review refreshes, shows real risk changes and resets for another task', () => {
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 }, risk_level: 'high' }),
    finding('b', { transaction_scope: { payment_doc_id: 1 }, risk_level: 'medium' })]
  const view = render(<PaymentReviewSummary taskCode="A" documents={documents} review={summaryReview(rows)} selectedDocumentId={null} />)
  const texts = () => Array.from(document.querySelectorAll('.prs-issue-card .prs-brief-text')).map(item => item.textContent)
  expect(texts()).toEqual(['需核实 a', '需核实 b'])
  const updated = [{ ...rows[0], risk_level: 'low' }, { ...rows[1], risk_level: 'high' }] as BusinessReviewFinding[]
  view.rerender(<PaymentReviewSummary taskCode="A" documents={documents} review={{ ...summaryReview(updated), run_id: 6 }} selectedDocumentId={null} />)
  expect(texts()).toEqual(['需核实 a', '需核实 b'])
  expect(screen.getByRole('button', { name: /低风险 需核实 a/ })).toBeTruthy()
  view.rerender(<PaymentReviewSummary taskCode="B" documents={documents} review={summaryReview(updated)} selectedDocumentId={null} />)
  expect(texts()).toEqual(['需核实 b', '需核实 a'])
})

it('does not invent risk for the old commitment gap and removes it when the new run no longer reports it', () => {
  const gap = '已取得提款承诺全文，但未提供适用标准文本及版本，无法核对一致性'
  const commitment = finding('R15S01', { reason: gap, risk_level: null })
  const makeReview = (rows: BusinessReviewFinding[], items: unknown[], run_id: number) => ({
    run_id, is_current: true, findings: rows, review_summary: { sections: [{ key: 'general', items }] },
  }) as unknown as BusinessReviewRun
  const view = render(<PaymentReviewSummary documents={[]} selectedDocumentId={null} review={makeReview([commitment], [
    { key: 'R15S01', reason: gap, finding_ids: ['R15S01'], risk_level: null },
  ], 25)} />)
  expect(screen.getByText(gap)).toBeTruthy()
  expect(document.querySelector('.prs-risk')).toBeNull()
  view.rerender(<PaymentReviewSummary documents={[]} selectedDocumentId={null} review={makeReview([
    { ...commitment, status: 'pass', risk_level: 'low', reason: '与Demo英文模板一致' },
  ], [], 27)} />)
  expect(screen.queryByText(gap)).toBeNull()
})

it('shows one common gap with affected checks and keeps both grouped and individual detail entries', () => {
  const rows = [finding('effective', { rule_name: '合同生效条件', risk_level: 'medium' }),
    finding('expiry', { rule_name: '合同有效期', risk_level: 'high' })]
  const review = { is_current: true, findings: rows, review_summary: { sections: [{ key: 'general', items: [{
    key: 'effective', reason: '缺少合同通用条款，相关检查暂无法完成。', finding_ids: ['effective', 'expiry'],
    affected_checks: [{ finding_id: 'effective', name: '合同生效条件' }, { finding_id: 'expiry', name: '合同有效期' }],
  }] }] } } as unknown as BusinessReviewRun
  const onSelectFindings = vi.fn()
  render(<PaymentReviewSummary documents={[]} review={review} selectedDocumentId={null} onSelectFindings={onSelectFindings} />)
  expect(document.querySelectorAll('.prs-summary-point')).toHaveLength(1)
  const affected = screen.getByText(/影响 2 项检查/)
  const card = affected.closest('.prs-issue-card')
  expect(card).toBeTruthy()
  expect(card?.contains(screen.getByRole('button', { name: /高风险 缺少合同通用条款/ }))).toBe(true)
  expect(card?.contains(screen.getByRole('button', { name: '合同有效期' }))).toBe(true)
  fireEvent.click(screen.getByRole('button', { name: /高风险 缺少合同通用条款/ }))
  expect(onSelectFindings).toHaveBeenLastCalledWith(['effective', 'expiry'])
  fireEvent.click(screen.getByRole('button', { name: '合同有效期' }))
  expect(onSelectFindings).toHaveBeenLastCalledWith(['expiry'])
  fireEvent.click(screen.getByRole('button', { name: '合同生效条件' }))
  expect(onSelectFindings).toHaveBeenLastCalledWith(['effective'])
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  expect(onSelectFindings).toHaveBeenLastCalledWith([])
})

it('does not hide independent findings just because their displayed wording is identical', () => {
  const rows = [finding('amount', { reason: '有实质差异', risk_level: 'high', transaction_scope: { payment_doc_id: 1 } }),
    finding('entity', { reason: '有实质差异', risk_level: 'medium', transaction_scope: { payment_doc_id: 1 } })]
  const onSelectFindings = vi.fn()
  render(<PaymentReviewSummary documents={documents} review={summaryReview(rows)} selectedDocumentId={null} onSelectFindings={onSelectFindings} />)
  expect(screen.getAllByText('有实质差异')).toHaveLength(2)
  fireEvent.click(screen.getByRole('button', { name: /中风险 有实质差异/ }))
  expect(onSelectFindings).toHaveBeenLastCalledWith(['entity'])
})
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
it('keeps section introductions short without repeating case facts or hiding risks', () => {
  const docs = [{ ...documents[0], fields: { remitter_name: '付款人', payee: '收款人', currency: 'USD', amount: '200000.00', purpose: '货物清单'.repeat(100) } }] as DocumentOut[]
  const rows = [finding('risk', { dimension: 'E', risk_level: 'medium', reason: '真实合规缺证' }),
    finding('goods', { transaction_scope: { payment_doc_id: 1 }, risk_level: 'high', reason: '合同与发票标的不一致' })]
  const review = summaryReview(rows)
  ;(review.review_summary as any).sections.push({ key: 'compliance', items: [{ key: 'risk', reason: '真实合规缺证', finding_ids: ['risk'] }] })
  render(<PaymentReviewSummary documents={docs} review={review} selectedDocumentId={null} />)
  expect(screen.getByRole('button', { name: /第1笔支付/ }).textContent).toContain('核对本笔支付与关联合同、发票等支持材料。')
  expect(screen.getByRole('button', { name: /全案合规/ }).textContent).toContain('结合全案材料核对合规要求')
  expect(screen.queryByText(/货物清单|200000/)).toBeNull()
  expect(screen.getByRole('button', { name: /高风险 合同与发票标的不一致/ })).toBeTruthy()
  expect(screen.getByRole('button', { name: /中风险 真实合规缺证/ })).toBeTruthy()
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
it('distinguishes a pending read from an empty review without hiding existing results', () => {
  const { rerender } = render(<PaymentReviewSummary documents={documents} review={null} selectedDocumentId={null} refreshing />)
  expect(screen.getByText('正在读取审核结果…')).toBeTruthy()
  expect(screen.queryByText('尚无审核结果。')).toBeNull()
  rerender(<PaymentReviewSummary documents={documents} review={null} selectedDocumentId={null} />)
  expect(screen.getByText('尚无审核结果。')).toBeTruthy()
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 } })]
  rerender(<PaymentReviewSummary documents={documents} review={summaryReview(rows)} selectedDocumentId={null} refreshing />)
  expect(screen.getByText('需核实 a')).toBeTruthy()
  expect(screen.queryByText('正在读取审核结果…')).toBeNull()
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
  for (const row of rows) expect(screen.getAllByText(row.reason)).toHaveLength(1)
  for (const row of rows.filter(row => row.risk_level !== 'low')) {
    expect(screen.getByRole('button', { name: new RegExp(`具体问题${row.finding_id.split('-')[1]}`) }).textContent).toContain(row.reason)
  }
  expect(document.querySelectorAll('.prs-other-points')).toHaveLength(1)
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
