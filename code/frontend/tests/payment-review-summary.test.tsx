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
it('shows each payment actual facts, keeps the two amounts separate and retains compliance risks', () => {
  const docs = [
    { ...documents[0], fields: { remitter_name: '付款人 A', payee: '收款人 A', currency: 'USD', amount: '300000.00', purpose: '设备款' } },
    { ...documents[1], fields: { remitter_name: '付款人 B', payee: '收款人 B', currency: 'USD', amount: '200000.00', purpose: '运费' } },
    { id: 3, type_code: 'DRAWDOWN_INSTRUCTION', fields: { borrower: '借款人 C', currency: 'USD', amount: '500000.00', purpose: '采购设备' } },
  ] as DocumentOut[]
  const rows = [finding('risk', { dimension: 'E', risk_level: 'medium', reason: '真实合规缺证' }),
    finding('goods', { transaction_scope: { payment_doc_id: 1 }, risk_level: 'high', reason: '合同与发票标的不一致' }),
    finding('second', { transaction_scope: { payment_doc_id: 2 }, risk_level: 'low' })]
  const review = summaryReview(rows)
  ;(review.review_summary as any).sections.push({ key: 'compliance', items: [{ key: 'risk', reason: '真实合规缺证', finding_ids: ['risk'] }] })
  render(<PaymentReviewSummary documents={docs} review={review} selectedDocumentId={null} />)
  const firstPayment = screen.getByRole('button', { name: /^第1笔支付/ })
  const secondPayment = screen.getByRole('button', { name: /^第2笔支付/ })
  const compliance = screen.getByRole('button', { name: /全案合规/ })
  expect(firstPayment.textContent).toContain('付款人 A → 收款人 A，USD 300,000.00，用途：设备款')
  expect(firstPayment.textContent).not.toContain('200,000')
  expect(secondPayment.textContent).toContain('付款人 B → 收款人 B，USD 200,000.00，用途：运费')
  expect(secondPayment.textContent).not.toContain('300,000')
  expect(compliance.textContent).toContain('本案提款为USD 500,000.00，涉及2笔支付，收款方为收款人 A、收款人 B。')
  expect(compliance.textContent).not.toMatch(/付款人 A|付款人 B|第1笔支付|第2笔支付|300,000|200,000|设备款|运费|采购设备/)
  expect(compliance.textContent).not.toContain('USD 1,000,000')
  expect(screen.getByRole('button', { name: /高风险 合同与发票标的不一致/ })).toBeTruthy()
  expect(screen.getByRole('button', { name: /中风险 真实合规缺证/ })).toBeTruthy()
})
it('keeps separate drawdown currencies and states missing compliance facts without inventing totals or payees', () => {
  const review = summaryReview([finding('risk', { dimension: 'E' })])
  ;(review.review_summary as any).sections.push({ key: 'compliance', items: [{ key: 'risk', reason: '真实合规缺证', finding_ids: ['risk'] }] })
  const docs = [
    { id: 3, type_code: 'DRAWDOWN_INSTRUCTION', fields: { currency: 'USD', amount: '10' } },
    { id: 4, type_code: 'DRAWDOWN_INSTRUCTION', fields: { currency: 'EUR', amount: '20' } },
    { ...documents[0], fields: {} },
  ] as DocumentOut[]
  const view = render(<PaymentReviewSummary documents={docs} review={review} selectedDocumentId={null} />)
  expect(screen.getByRole('button', { name: /全案合规/ }).textContent).toContain('本案提款为USD 10、EUR 20，涉及1笔支付，收款方为收款人未识别。')
  view.rerender(<PaymentReviewSummary documents={[]} review={review} selectedDocumentId={null} />)
  expect(screen.getByRole('button', { name: /全案合规/ }).textContent).toContain('本案提款信息未提供，支付指令未提供。')
})
it('shows a selected material fact without fabricating missing fields', () => {
  const docs = [...documents, { id: 3, type_code: 'COMMERCIAL_CONTRACT', doc_code: 'C-3', fields: { goods_or_service: '钢卷' } }] as DocumentOut[]
  const review = { ...summaryReview([finding('general')]), review_summary: { sections: [
    { key: 'general', items: [{ key: 'general', reason: '需核实合同', finding_ids: ['general'] }] },
  ] } } as unknown as BusinessReviewRun
  render(<PaymentReviewSummary documents={docs} review={review} selectedDocumentId={3} />)
  const group = screen.getByRole('button', { name: /提款与全案/ })
  expect(screen.getByText('当前材料：商业合同（C-3）：钢卷。')).toBeTruthy()
  expect(group.textContent).toContain('提款金额、币种及用途未提供。')
})
it('uses current payment values without importing linked material lists or another payment purpose', () => {
  const docs = [
    { ...documents[0], fields: { remitter_name: '旧付款人', payee: '旧收款人', purpose: '旧用途', amount: '12', currency: 'CNY' },
      field_decisions: { remitter_name: { value: null }, payee: { value: '当前收款人' }, purpose: { value: '' } } },
    { ...documents[1], fields: { _parsing_current: { fields: { amount: { final_value: '37.5' }, currency: { machine: { value: 'EUR' } } } } } },
    { id: 3, doc_code: 'C3', type_code: 'COMMERCIAL_CONTRACT', fields: { goods_or_service: '钢卷' } },
    { id: 4, doc_code: 'C4', type_code: 'COMMERCIAL_CONTRACT', fields: { goods_or_service: '设备' } },
  ] as DocumentOut[]
  const rows = [finding('a', { transaction_scope: { payment_doc_id: 1 } }), finding('b', { transaction_scope: { payment_doc_id: 2 } })]
  render(<PaymentReviewSummary documents={docs} review={summaryReview(rows)} selectedDocumentId={null} paymentMaterialIds={new Map([[1, [3]], [2, [4]]])} />)
  const first = screen.getByRole('button', { name: /^第1笔支付/ })
  const second = screen.getByRole('button', { name: /^第2笔支付/ })
  expect(first.textContent).toContain('付款人未识别 → 当前收款人，CNY 12')
  expect(first.textContent).toContain('用途未提供')
  expect(first.textContent).not.toMatch(/旧付款人|旧收款人|旧用途|钢卷|设备/)
  expect(second.textContent).toContain('EUR 37.5')
  expect(second.textContent).not.toContain('设备')
  expect(second.textContent).not.toContain('钢卷')
})
it('does not resurrect a cleared parsing value and keeps a material introduction before review results exist', () => {
  const docs = [{ ...documents[0], fields: { _parsing_current: { fields: {
    purpose: { final_value: null, machine: { value: '旧用途' } },
  } } } }, { id: 3, doc_code: 'C3', type_code: 'COMMERCIAL_CONTRACT', fields: { buyer: '买方 A', goods_or_service: '钢卷', currency: 'EUR', amount: '800' } }] as DocumentOut[]
  const view = render(<PaymentReviewSummary documents={docs} review={summaryReview([finding('a', { transaction_scope: { payment_doc_id: 1 } })])} selectedDocumentId={null} />)
  expect(screen.getByRole('button', { name: /^第1笔支付/ }).textContent).toContain('用途未提供')
  expect(screen.queryByText(/旧用途/)).toBeNull()
  view.rerender(<PaymentReviewSummary documents={docs} review={null} selectedDocumentId={3} />)
  expect(screen.getByText('当前材料：商业合同（C3）：买方 A；钢卷；EUR 800。')).toBeTruthy()
  expect(screen.getByText('尚无审核结果。')).toBeTruthy()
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
