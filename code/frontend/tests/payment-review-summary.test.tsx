import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import type { BusinessReviewFinding, BusinessReviewRun, DocumentOut } from '@/types'
import PaymentReviewSummary, { partitionReview } from '@/views/task-object/PaymentReviewSummary'

afterEach(cleanup)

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
  expect(screen.getByText(/影响 2 项检查/)).toBeTruthy()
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
it('identifies each payment with its own facts without repeating a field list', () => {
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
  expect(screen.getByText('第1笔支付：付款方 A → 收款方 B，USD 1200，用途未提供。')).toBeTruthy()
  expect(screen.queryByText(/当前材料信息/)).toBeNull()
  expect(screen.getByText('第2笔支付：付款人未识别 → 收款人未识别，币种未识别 金额未识别，用途未提供。')).toBeTruthy()
  expect(screen.getByText(/^提款金额、币种及用途未提供。第1笔支付：/)).toBeTruthy()
  expect(screen.getAllByText('需核实 a')).toHaveLength(1)
})
it('uses current field decisions and cached parsing facts without inventing missing values', () => {
  const docs = [{ ...documents[0], fields: { payee: '旧收款人', remitter_name: '旧付款人',
    _parsing_current: { fields: { amount: { final_value: '850' }, currency: { machine: { value: 'CNY' } } } } },
    field_decisions: { payee: { value: '当前收款人' }, remitter_name: { value: null } } },
    { ...documents[1], fields: { remitter_name: '另一付款人', payee: '另一收款人', amount: '600', currency: 'EUR', purpose: '设备货款' } },
  ] as DocumentOut[]
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 } }), finding('b', { transaction_scope: { payment_doc_id: 2 } })]
  render(<PaymentReviewSummary documents={docs} review={summaryReview(rows)} selectedDocumentId={null} />)
  expect(screen.getByText('第1笔支付：付款人未识别 → 当前收款人，CNY 850，用途未提供。')).toBeTruthy()
  expect(screen.getByText('第2笔支付：另一付款人 → 另一收款人，EUR 600，用于设备货款。')).toBeTruthy()
  expect(screen.queryByText(/旧付款人|旧收款人/)).toBeNull()
})
it('describes the actual drawdown without adding another field table', () => {
  const docs = [{ id: 3, type_code: 'DRAWDOWN_INSTRUCTION', fields: { borrower: '借款方 A', amount: '3000', currency: 'USD', purpose: '营运资金' } }] as DocumentOut[]
  const review = { is_current: true, findings: [finding('a')], review_summary: { sections: [
    { key: 'general', items: [{ key: 'a', reason: '全案问题', finding_ids: ['a'] }] },
  ] } } as unknown as BusinessReviewRun
  render(<PaymentReviewSummary documents={docs} review={review} selectedDocumentId={null} />)
  expect(screen.getByText(/本次提款：借款方 A，USD 3000，用于营运资金。/)).toBeTruthy()
  expect(screen.queryByRole('table')).toBeNull()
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
it('uses only explicitly linked current goods facts and retains their source instead of guessing a payment purpose', () => {
  const docs = [...documents, { id: 3, doc_code: 'C1', type_code: 'COMMERCIAL_CONTRACT', fields: { goods_or_service: '钢卷' } },
    { id: 4, doc_code: 'I1', type_code: 'PROFORMA_INVOICE', fields: { goods_or_service: '钢卷' } },
    { id: 5, doc_code: 'C2', type_code: 'COMMERCIAL_CONTRACT', fields: { goods_or_service: '设备' } },
    { id: 6, type_code: 'COMMERCIAL_CONTRACT', fields: { goods_or_service: '不应泄入的旧货物' },
      field_decisions: { goods_or_service: { value: null } } },
    { id: 7, type_code: 'COMMERCIAL_CONTRACT', fields: { goods_or_service: '未关联的货物' } },
  ] as DocumentOut[]
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 } }), finding('b', { transaction_scope: { payment_doc_id: 2 } })]
  render(<PaymentReviewSummary documents={docs} review={summaryReview(rows)} selectedDocumentId={null}
    paymentMaterialIds={new Map([[1, [3, 4, 6, 999]], [2, [5]]])} />)
  const first = screen.getByRole('button', { name: /第1笔支付/ })
  const second = screen.getByRole('button', { name: /第2笔支付/ })
  expect(first.textContent).toContain('商业合同、形式发票记载标的：钢卷')
  expect(first.textContent).not.toMatch(/C1|I1/)
  expect(first.textContent?.match(/钢卷/g)).toHaveLength(1)
  expect(first.textContent).not.toContain('设备')
  expect(second.textContent).toContain('商业合同记载标的：设备')
  expect(second.textContent).not.toContain('钢卷')
  expect(screen.queryByText(/不应泄入的旧货物|未关联的货物/)).toBeNull()
})
it('retains the payment purpose and different linked descriptions without deciding that they agree', () => {
  const docs = [{ ...documents[0], fields: { purpose: '货款' } },
    { id: 3, doc_code: 'C1', type_code: 'COMMERCIAL_CONTRACT', fields: { goods_or_service: '钢卷' } },
    { id: 4, doc_code: 'I1', type_code: 'PROFORMA_INVOICE', fields: { goods_or_service: '设备' } },
  ] as DocumentOut[]
  render(<PaymentReviewSummary documents={docs} review={summaryReview([finding('a', { transaction_scope: { payment_doc_id: 1 } })])}
    selectedDocumentId={null} paymentMaterialIds={new Map([[1, [3, 4]]])} />)
  const text = screen.getByRole('button', { name: /第1笔支付/ }).textContent
  expect(text).toContain('用于货款')
  expect(text).toContain('商业合同记载标的：钢卷；形式发票记载标的：设备')
  expect(text).not.toMatch(/一致|确认购买/)
})
it('puts actual drawdown and each payment ahead of compliance issues without combining their amounts', () => {
  const docs = [{ id: 3, type_code: 'DRAWDOWN_INSTRUCTION', fields: { borrower: '借款方 A', currency: 'CNY', amount: '12000000', purpose: '营运资金' } },
    { ...documents[0], fields: { remitter_name: '付款方 A', payee: '收款方 B', currency: 'CNY', amount: '400000', purpose: '货款' } },
    { ...documents[1], fields: { remitter_name: '付款方 A', payee: '收款方 C', currency: 'USD', amount: '5000' } },
  ] as DocumentOut[]
  const onSelectFindings = vi.fn()
  const review = { is_current: true, findings: [finding('risk', { dimension: 'E', risk_level: 'medium' })], review_summary: { sections: [
    { key: 'compliance', items: [{ key: 'risk', reason: '真实合规缺证', finding_ids: ['risk'] }] },
  ] } } as unknown as BusinessReviewRun
  render(<PaymentReviewSummary documents={docs} review={review} selectedDocumentId={null} onSelectFindings={onSelectFindings} />)
  const heading = screen.getByRole('button', { name: /全案合规/ })
  expect(heading.textContent).toContain('本次提款：借款方 A，CNY 12000000，用于营运资金')
  expect(heading.textContent).toContain('第1笔支付：付款方 A → 收款方 B，CNY 400000，用于货款')
  expect(heading.textContent).toContain('第2笔支付：付款方 A → 收款方 C，USD 5000，用途未提供')
  expect(heading.textContent).not.toMatch(/合计|合规通过|流动资金贷款/)
  expect(screen.getByRole('button', { name: /中风险 真实合规缺证/ })).toBeTruthy()
  fireEvent.click(heading)
  expect(onSelectFindings).toHaveBeenCalledWith(['risk'])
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
