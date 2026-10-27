import { App } from 'antd'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import BusinessReviewPanel from '../src/business-review/BusinessReviewPanel'
import type { BusinessReview } from '../src/business-review/types'
import { businessReviewApi as api } from '../src/business-review/api'

vi.mock('../src/business-review/api', () => ({ businessReviewApi: { businessReview: vi.fn(), runBusinessReview: vi.fn(), disposeBusinessReview: vi.fn(), correctBusinessField: vi.fn(), reviewTradeTermsScope: vi.fn(), retryBusinessReview: vi.fn(), recoverBusinessReview: vi.fn(), businessReviewAudit: vi.fn() } }))
const empty: BusinessReview = { status: 'not_started', stale: false, report: null }
function review(ready = false): BusinessReview {
  return { id: 'run', status: 'completed', stale: false, revision: 1, input_digest: 'input', report: {
    input_digest: 'input', task_code: 'test', ruleset: 'review-test', business_date: '2026-10-12', ready_to_complete: ready,
    counts: { pass: ready ? 1 : 0, fail: ready ? 0 : 1, pending: 0 }, trace: [], findings: [{
      id: 'B01', rule_id: 'B01', name: '支付覆盖', group: '资金', rule_source: '测试规则',
      status: ready ? 'pass' : 'fail', reason: ready ? '已核对当前材料' : '支付合计不足', lane: 'rule', route: 'none',
      evidence: [], original_status: null, model_version: null, probability: null, notes: [],
    }],
  } }
}
function panel(code = 'CASE1', canReview = true, onReady = vi.fn(), readOnly = false) {
  return { onReady, element: <App><BusinessReviewPanel code={code} canReview={canReview} readOnly={readOnly} onReady={onReady} onChanged={vi.fn()} onSource={vi.fn()} /></App> }
}
beforeEach(() => vi.clearAllMocks())

describe('business review workflow', () => {
  it('shows the disputed goods row and opens its exact original evidence', async () => {
    const current = review()
    const finding = current.report!.findings[0]
    finding.id = 'T09:item:0'; finding.rule_id = 'T09'; finding.name = '货物数量'
    finding.reason = '商品 Steel A 单项超量，不能用其他商品的少量抵消'
    finding.evidence = [{ ref: 'IV1._records.line_items[1].quantity:0', doc_code: 'IV1',
      field: '_records.line_items[1].quantity:0', value: '50', file: 'uploads/invoice.pdf',
      page: 2, bbox: [.1, .2, .8, .25], quote: '50', confidence: .99, verification: 'ocr' }]
    vi.mocked(api.businessReview).mockResolvedValue(current)
    const onSource = vi.fn()
    const view = render(<App><BusinessReviewPanel code="CASE1" canReview onReady={vi.fn()} onChanged={vi.fn()} onSource={onSource} /></App>)
    await screen.findByText(finding.reason)
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    expect(await screen.findByText('IV1 · 货物明细第 2 行 · 数量：50（第 2 页）')).toBeTruthy()
    fireEvent.click(await screen.findByRole('button', { name: '查看原件' }))
    expect(onSource).toHaveBeenCalledWith(finding.evidence[0])
  })
  it('records whole-document review separately with explicit incomplete defaults and invalidates the report', async () => {
    const before = review()
    const finding = before.report!.findings[0]
    finding.id = 'T13'; finding.rule_id = 'T13'; finding.status = 'pending'; finding.route = 'facts'
    finding.reason = '背面引用条款范围尚未核实'
    finding.evidence = [{ ref: 'CT1.trade_terms_scope', doc_code: 'CT1', field: 'trade_terms_scope', value: null,
      file: 'uploads/contract.pdf', page: 1, bbox: null, quote: '', confidence: null, verification: 'unknown' }]
    vi.mocked(api.businessReview).mockResolvedValueOnce(before).mockResolvedValueOnce({ ...before, stale: true })
    vi.mocked(api.reviewTradeTermsScope).mockResolvedValue({ requires_rerun: true })
    const p = panel(); const view = render(p.element)
    await screen.findByText('背面引用条款范围尚未核实')
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    fireEvent.click(await screen.findByRole('button', { name: '核读完整条款' }))
    expect(screen.getByText('尚未核读完毕')).toBeTruthy()
    expect(screen.getByText('引用材料缺失，须先补件')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    expect(api.reviewTradeTermsScope).not.toHaveBeenCalled()
    fireEvent.mouseDown(screen.getByLabelText('是否已核读全部页面'))
    fireEvent.click(await screen.findByText('已逐页核读'))
    fireEvent.mouseDown(screen.getByLabelText('背面及引用条款'))
    fireEvent.click(await screen.findByText('原件没有引用其他条款'))
    fireEvent.change(screen.getByLabelText('完整相关条款及页码（支付、定价、收款等）'), { target: { value: '第1页：T/T。合成用例完整条款。' } })
    fireEvent.change(screen.getByLabelText('原件对应文字'), { target: { value: 'Synthetic complete terms T/T' } })
    fireEvent.change(screen.getByLabelText('核读范围及理由（至少10字）'), { target: { value: '合成用例核读本份原件全部页面及引用条款后记录' } })
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    await waitFor(() => expect(api.reviewTradeTermsScope).toHaveBeenCalledWith('CASE1', expect.objectContaining({
      input_digest: 'input', doc_code: 'CT1', all_pages_checked: true, references: 'none', page: 1,
    })))
    expect(api.correctBusinessField).not.toHaveBeenCalled()
    await screen.findByText('材料已变化，下方为旧版结果，请重新审核')
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('keeps whole-term review unavailable for an archived report', async () => {
    const current = review()
    current.report!.findings[0].evidence = [{ ref: 'CT1.trade_terms_scope', doc_code: 'CT1', field: 'trade_terms_scope', value: null,
      file: 'uploads/contract.pdf', page: 1, bbox: null, quote: '', confidence: null, verification: 'unknown' }]
    vi.mocked(api.businessReview).mockResolvedValue(current)
    const p = panel('CASE1', true, vi.fn(), true); const view = render(p.element)
    await screen.findByText('支付合计不足')
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    expect((await screen.findByRole('button', { name: '核读完整条款' }) as HTMLButtonElement).disabled).toBe(true)
    expect(api.reviewTradeTermsScope).not.toHaveBeenCalled()
  })
  it('offers separate invoice clause verification from the timing item without treating a missing extraction as absence', async () => {
    const before = review()
    const finding = before.report!.findings[0]
    finding.id = 'T04'; finding.rule_id = 'T04'; finding.name = '提款账期与条款时序'
    finding.status = 'pending'; finding.route = 'facts'; finding.reason = '发票条款需要核读'
    finding.evidence = [{ ref: 'IV1.payment_terms', doc_code: 'IV1', field: 'payment_terms', value: null,
      file: 'uploads/invoice.pdf', page: 1, bbox: null, quote: '', confidence: null, verification: 'unknown' }]
    vi.mocked(api.businessReview).mockResolvedValue(before)
    const p = panel(); const view = render(p.element)
    await screen.findByText('发票条款需要核读')
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    fireEvent.click(await screen.findByRole('button', { name: '核读是否未约定支付条款' }))
    expect(screen.getByText('尚未确认未约定')).toBeTruthy()
    expect(screen.getByText(/请核读整份合同、订单或发票/)).toBeTruthy()
    expect(api.correctBusinessField).not.toHaveBeenCalled()
  })
  it('records a separate boolean payment-clause absence check with source and reason then invalidates the report', async () => {
    const before = review()
    const finding = before.report!.findings[0]
    finding.id = 'T13'; finding.rule_id = 'T13'; finding.name = '合同约定支付方式'
    finding.status = 'pending'; finding.route = 'facts'; finding.reason = '合同支付条款尚未核读'
    finding.evidence = [{ ref: 'CT1.contract_no', doc_code: 'CT1', field: 'contract_no', value: 'CONTRACT-1',
      file: 'uploads/contract.pdf', page: 1, bbox: null, quote: 'CONTRACT-1', confidence: .99, verification: 'ocr' }]
    vi.mocked(api.businessReview).mockResolvedValueOnce(before).mockResolvedValueOnce({ ...before, stale: true })
    vi.mocked(api.correctBusinessField).mockResolvedValue({ requires_rerun: true, input_digest: 'new-input', audit_id: 'audit' })
    const p = panel(); const view = render(p.element)
    await screen.findByText('合同支付条款尚未核读')
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    fireEvent.click(await screen.findByRole('button', { name: '核读是否未约定支付条款' }))
    expect(screen.getByText('尚未确认未约定')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    expect(api.correctBusinessField).not.toHaveBeenCalled()
    fireEvent.mouseDown(screen.getByLabelText('是否已核读并确认未约定支付条款'))
    fireEvent.click(await screen.findByText('已核读，原件未约定'))
    fireEvent.change(screen.getByLabelText('原件对应文字'), { target: { value: '核查原件全部两页的交易条款及签署部分，无支付条款' } })
    fireEvent.change(screen.getByLabelText('更正原因（至少10字）'), { target: { value: '合成用例模拟审核人核读完整合同，确认未约定支付条款' } })
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    await waitFor(() => expect(api.correctBusinessField).toHaveBeenCalledWith('CASE1', expect.objectContaining({
      value: true, input_digest: 'input', doc_code: 'CT1', field: 'payment_terms_absence_checked', page: 1,
    })))
    await screen.findByText('材料已变化，下方为旧版结果，请重新审核')
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('keeps payment-clause absence verification unavailable for an archived report', async () => {
    const current = review()
    const finding = current.report!.findings[0]
    finding.id = 'T13'; finding.rule_id = 'T13'; finding.status = 'pending'; finding.route = 'facts'
    finding.evidence = [{ ref: 'CT1.contract_no', doc_code: 'CT1', field: 'contract_no', value: 'CONTRACT-1',
      file: 'uploads/contract.pdf', page: 1, bbox: null, quote: 'CONTRACT-1', confidence: .99, verification: 'ocr' }]
    vi.mocked(api.businessReview).mockResolvedValue(current)
    const p = panel('CASE1', true, vi.fn(), true); const view = render(p.element)
    await screen.findByText('支付合计不足')
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    expect((screen.getByRole('button', { name: '核读是否未约定支付条款' }) as HTMLButtonElement).disabled).toBe(true)
    expect(api.correctBusinessField).not.toHaveBeenCalled()
  })
  it('keeps an archived report read-only while allowing history access', async () => {
    vi.mocked(api.businessReview).mockResolvedValue(review(true))
    const p = panel('CASE1', true, vi.fn(), true); render(p.element)
    await screen.findByText('已核对当前材料')
    expect((screen.getByRole('button', { name: '审核当前材料' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '重试待处理项' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '查看历史报告' }) as HTMLButtonElement).disabled).toBe(false)
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('operators can read results but cannot start or dispose a review', async () => {
    vi.mocked(api.businessReview).mockResolvedValue(review())
    const p = panel('CASE1', false); render(p.element)
    await screen.findByText('支付合计不足')
    expect(screen.queryByRole('button', { name: '审核当前材料' })).toBeNull()
    expect(screen.queryByRole('button', { name: '人工复核' })).toBeNull()
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('shows a facility allocation cell with its original page without offering a scalar correction', async () => {
    const current = review()
    current.report!.findings[0].evidence = [{ ref: 'F1._records.borrower_allocations[0].amount:0', doc_code: 'F1',
      field: '_records.borrower_allocations[0].amount', value: '1000.01', file: 'uploads/fol.pdf',
      page: 8, bbox: [.1, .2, .8, .25], quote: 'USD 1000.01', confidence: .99, verification: 'ocr' }]
    vi.mocked(api.businessReview).mockResolvedValue(current)
    const p = panel(); const view = render(p.element)
    await screen.findByText('支付合计不足')
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    await screen.findByText('F1 · 主体授信分配第 1 行 · 金额：1000.01（第 8 页）')
    expect(screen.getByRole('button', { name: '查看原件' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: '纠正并留痕' })).toBeNull()
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('keeps both pages of a complete facility clause readable and opens the selected original', async () => {
    const current = review()
    const onSource = vi.fn()
    current.report!.findings[0].evidence = [28, 29].map((page, index) => ({
      ref: `F1._records.facility_terms[0].clause_text:${index}`, doc_code: 'F1',
      field: `_records.facility_terms[0].clause_text:${index}`, value: '完整条件及续文',
      file: 'uploads/fol.pdf', page, bbox: [.1, .2, .8, .8], quote: `第${page}页原文`, confidence: .99, verification: 'ocr',
    }))
    vi.mocked(api.businessReview).mockResolvedValue(current)
    const view = render(<App><BusinessReviewPanel code="CASE1" canReview onReady={vi.fn()} onChanged={vi.fn()} onSource={onSource} /></App>)
    await screen.findByText('支付合计不足')
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    await screen.findByText('F1 · 授信条款第 1 行 · 完整条款：完整条件及续文（第 29 页）')
    fireEvent.click(screen.getAllByRole('button', { name: '查看原件' })[1])
    expect(onSource).toHaveBeenCalledWith(current.report!.findings[0].evidence[1])
    expect(screen.queryByRole('button', { name: '纠正并留痕' })).toBeNull()
  })
  it('runs the current case and preserves a non-waivable deterministic difference', async () => {
    vi.mocked(api.businessReview).mockResolvedValue(empty)
    vi.mocked(api.runBusinessReview).mockResolvedValue(review())
    const p = panel(); render(p.element)
    await screen.findByText('当前材料尚无业务审核结果')
    fireEvent.click(screen.getByRole('button', { name: '审核当前材料' }))
    await screen.findByText('支付合计不足')
    expect(api.runBusinessReview).toHaveBeenCalledWith('CASE1')
    expect((screen.getByRole('button', { name: '人工复核' }) as HTMLButtonElement).disabled).toBe(true)
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('a stale pass never enables completion and refresh reads the current version', async () => {
    vi.mocked(api.businessReview).mockResolvedValueOnce({ ...review(true), stale: true }).mockResolvedValueOnce(review(true))
    const p = panel(); render(p.element)
    await screen.findByText('材料已变化，下方为旧版结果，请重新审核')
    expect(p.onReady).toHaveBeenLastCalledWith(false)
    fireEvent.click(screen.getByRole('button', { name: '刷新结论' }))
    await waitFor(() => expect(p.onReady).toHaveBeenLastCalledWith(true))
    expect(api.businessReview).toHaveBeenCalledTimes(2)
  })
  it('a late response from the previous case cannot enable the new case', async () => {
    let finish!: (v: BusinessReview) => void
    vi.mocked(api.businessReview).mockReturnValueOnce(new Promise(resolve => { finish = resolve })).mockResolvedValueOnce(empty)
    const ready = vi.fn(); const view = render(panel('OLD', true, ready).element)
    view.rerender(panel('NEW', true, ready).element)
    await screen.findByText('当前材料尚无业务审核结果')
    finish(review(true))
    await waitFor(() => expect(api.businessReview).toHaveBeenLastCalledWith('NEW'))
    expect(ready).not.toHaveBeenCalledWith(true)
  })
  it('a failed execution keeps existing differences and leaves completion disabled', async () => {
    vi.mocked(api.businessReview).mockResolvedValue(review())
    vi.mocked(api.runBusinessReview).mockRejectedValue(new Error('service unavailable'))
    const p = panel(); render(p.element)
    await screen.findByText('支付合计不足')
    fireEvent.click(screen.getByRole('button', { name: '审核当前材料' }))
    await screen.findByText('审核未完成。已有差异不会因此变为通过，请检查服务后重试。')
    expect(screen.getByText('支付合计不足')).toBeTruthy()
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('lets a reviewer correct a missing OCR amount with exact text and invalidates the old report', async () => {
    const missing = review()
    const finding = missing.report!.findings[0]
    finding.status = 'pending'; finding.route = 'facts'; finding.reason = '支付金额尚待核实'
    finding.evidence = [{ ref: 'PI.amount', doc_code: 'PI', field: 'amount', value: null,
      file: 'uploads/payment.pdf', page: 1, bbox: null, quote: '', confidence: null, verification: 'unknown' }]
    vi.mocked(api.businessReview).mockResolvedValueOnce(missing).mockResolvedValueOnce({ ...missing, stale: true })
    vi.mocked(api.correctBusinessField).mockResolvedValue({ requires_rerun: true, input_digest: 'new-input', audit_id: 'audit' })
    const p = panel(); const view = render(p.element)
    await screen.findByText('支付金额尚待核实')
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    fireEvent.click(await screen.findByRole('button', { name: '纠正并留痕' }))
    const amount = screen.getByLabelText('原件中的正确内容')
    expect((amount as HTMLTextAreaElement).value).toBe('')
    fireEvent.change(amount, { target: { value: '440593.46' } })
    fireEvent.change(screen.getByLabelText('原件对应文字'), { target: { value: '440,593.46' } })
    fireEvent.change(screen.getByLabelText('更正原因（至少10字）'), { target: { value: '核对支付原件第一页，纠正机器未接纳的金额' } })
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    await waitFor(() => expect(api.correctBusinessField).toHaveBeenCalledWith('CASE1', expect.objectContaining({
      value: '440593.46', input_digest: 'input', doc_code: 'PI', field: 'amount', page: 1, quote: '440,593.46',
    })))
    await screen.findByText('材料已变化，下方为旧版结果，请重新审核')
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it.each(['9007199254740993.01', '9,007,199,254,740,993.0100'])('preserves the entered decimal exactly (%s) when the old field happened to be a number', async value => {
    const before = review()
    const finding = before.report!.findings[0]
    finding.evidence = [{ ref: 'PI.amount', doc_code: 'PI', field: 'amount', value: 440593.46,
      file: 'uploads/payment.pdf', page: 1, bbox: null, quote: '440593.46', confidence: .99, verification: 'ocr' }]
    vi.mocked(api.businessReview).mockResolvedValueOnce(before).mockResolvedValueOnce({ ...before, stale: true })
    vi.mocked(api.correctBusinessField).mockResolvedValue({ requires_rerun: true, input_digest: 'new-input', audit_id: 'audit' })
    const p = panel(); const view = render(p.element)
    await screen.findByText('支付合计不足')
    fireEvent.click(view.container.querySelector('.ant-table-row-expand-icon')!)
    fireEvent.click(await screen.findByRole('button', { name: '纠正并留痕' }))
    fireEvent.change(screen.getByLabelText('原件中的正确内容'), { target: { value } })
    fireEvent.change(screen.getByLabelText('原件对应文字'), { target: { value: `Synthetic ${value}` } })
    fireEvent.change(screen.getByLabelText('更正原因（至少10字）'), { target: { value: '合成边界用例核读原件，保留输入的每位数字及小数' } })
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    await waitFor(() => expect(api.correctBusinessField).toHaveBeenCalledWith('CASE1', expect.objectContaining({
      value, input_digest: 'input', doc_code: 'PI', field: 'amount',
    })))
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('retries unresolved findings with a reason and current revision, then displays the archived report', async () => {
    const before = review()
    before.report!.findings[0].status = 'pending'
    before.report!.findings[0].reason = '等待模型服务恢复'
    before.report!.counts = { pass: 0, fail: 0, pending: 1 }
    const after: BusinessReview = { ...review(true), revision: 2 }
    vi.mocked(api.businessReview).mockResolvedValue(before)
    vi.mocked(api.retryBusinessReview).mockResolvedValue(after)
    vi.mocked(api.businessReviewAudit).mockResolvedValue([{ id: 'archive', user_id: 3, kind: 'retry_started',
      reason: '模型服务已经恢复，本次重新研判待处理项', created_at: '2026-10-23T02:00:00Z',
      data: { previous_revision: 1, previous_report: before.report! } }])
    const p = panel(); render(p.element)
    await screen.findByText('等待模型服务恢复')
    fireEvent.click(screen.getByRole('button', { name: '重试待处理项' }))
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    expect(api.retryBusinessReview).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('重试原因（至少10字）'), { target: { value: '模型服务已经恢复，本次重新研判待处理项' } })
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    await waitFor(() => expect(api.retryBusinessReview).toHaveBeenCalledWith('CASE1', {
      input_digest: 'input', revision: 1, reason: '模型服务已经恢复，本次重新研判待处理项',
    }))
    await screen.findByText('已核对当前材料')
    expect(p.onReady).toHaveBeenLastCalledWith(true)
    fireEvent.click(screen.getByRole('button', { name: '查看历史报告' }))
    const header = await screen.findByText(/审核版本 1 ·/)
    fireEvent.click(header)
    await screen.findByText('等待模型服务恢复')
    expect(api.businessReviewAudit).toHaveBeenCalledWith('CASE1')
    expect(p.onReady).toHaveBeenLastCalledWith(true)
  })
  it('locks a running retry and never enables completion from the previous report', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...review(true), status: 'running' })
    const p = panel(); render(p.element)
    await screen.findByText('新一轮审核正在运行，下方为上轮报告，仅供查阅；请稍后刷新结论。')
    expect((screen.getByRole('button', { name: '审核当前材料' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '重试待处理项' }) as HTMLButtonElement).disabled).toBe(true)
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('keeps the old report visible after a failed retry and refreshes the failed revision', async () => {
    const before = review()
    before.report!.findings[0].status = 'pending'
    before.report!.counts = { pass: 0, fail: 0, pending: 1 }
    vi.mocked(api.businessReview).mockResolvedValueOnce(before).mockResolvedValueOnce({ ...before, status: 'failed', revision: 2 })
    vi.mocked(api.retryBusinessReview).mockRejectedValue(new Error('unreachable'))
    const p = panel(); render(p.element)
    await screen.findByText('支付合计不足')
    fireEvent.click(screen.getByRole('button', { name: '重试待处理项' }))
    fireEvent.change(screen.getByLabelText('重试原因（至少10字）'), { target: { value: '模型服务已经恢复，本次重新研判待处理项' } })
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    await screen.findByText('未决项重试未完成，原报告已保留，请刷新确认当前版本。')
    expect(screen.getByText('支付合计不足')).toBeTruthy()
    expect(p.onReady).toHaveBeenLastCalledWith(false)
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect((screen.getByRole('button', { name: '人工复核' }) as HTMLButtonElement).disabled).toBe(true)
  })
  it('requires an audited reason to recover a running review and keeps completion locked until done', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...review(true), status: 'running' })
    let finish!: (value: BusinessReview) => void
    vi.mocked(api.recoverBusinessReview).mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const p = panel(); render(p.element)
    fireEvent.click(await screen.findByRole('button', { name: '检查并恢复审核' }))
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    expect(api.recoverBusinessReview).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('恢复原因（至少10字）'), { target: { value: '服务重启后核对本轮材料并恢复尚未完成的审核' } })
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    await waitFor(() => expect(api.recoverBusinessReview).toHaveBeenCalledWith('CASE1', {
      input_digest: 'input', revision: 1, mode: 'resume', reason: '服务重启后核对本轮材料并恢复尚未完成的审核',
    }))
    expect(p.onReady).toHaveBeenLastCalledWith(false)
    expect((screen.getByRole('button', { name: '检查并恢复审核' }) as HTMLButtonElement).disabled).toBe(true)
    finish(review())
    await screen.findByText('支付合计不足')
    expect(p.onReady).toHaveBeenLastCalledWith(false)
  })
  it('retains a locked report when recovery is refused because another executor is still running', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ ...review(true), status: 'running' })
    vi.mocked(api.recoverBusinessReview).mockRejectedValue(new Error('executor still alive'))
    const p = panel(); render(p.element)
    fireEvent.click(await screen.findByRole('button', { name: '检查并恢复审核' }))
    fireEvent.change(screen.getByLabelText('恢复原因（至少10字）'), { target: { value: '检查审核服务是否已中断并尝试恢复本轮任务' } })
    fireEvent.click(screen.getByRole('button', { name: 'OK' }))
    await screen.findByText('未能接管本轮审核。原审核可能仍在执行，或材料、实现版本已变化；请刷新并查看提示。')
    expect(p.onReady).toHaveBeenLastCalledWith(false)
    expect((screen.getByRole('button', { name: '审核当前材料' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '重试待处理项' }) as HTMLButtonElement).disabled).toBe(true)
    expect(api.businessReview).toHaveBeenCalledTimes(2)
  })
})
