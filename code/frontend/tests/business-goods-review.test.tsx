import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import GoodsReviewDialog from '../src/business-review/GoodsReviewDialog'
import type { GoodsReviewContext } from '../src/business-review/types'
import { businessReviewApi as api } from '../src/business-review/api'

vi.mock('../src/business-review/api', () => ({ businessReviewApi: { goodsReviewContext: vi.fn(), reviewGoods: vi.fn() } }))
const context: GoodsReviewContext = { input_digest: 'a'.repeat(64), documents: [
  { doc_code: 'CT1', type_code: 'COMMERCIAL_CONTRACT', pdf_file: 'uploads/contract.pdf', file_sha256: 'b'.repeat(64), page_count: 2, verification: 'unreviewed', review: null },
  { doc_code: 'IV1', type_code: 'PROFORMA_INVOICE', pdf_file: 'uploads/invoice.pdf', file_sha256: 'c'.repeat(64), page_count: 1, verification: 'unreviewed', review: null },
] }
beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.goodsReviewContext).mockResolvedValue(context)
  vi.mocked(api.reviewGoods).mockResolvedValue({ requires_rerun: true, input_digest: 'new' })
})
function view(code = 'CASE') {
  const props = { code, inputDigest: context.input_digest, onClose: vi.fn(), onSaved: vi.fn().mockResolvedValue(undefined), onSource: vi.fn() }
  return { props, element: <GoodsReviewDialog {...props} /> }
}
async function choose(code: 'CT1' | 'IV1' = 'CT1') {
  await waitFor(() => expect((screen.getByRole('combobox', { name: '选择货物原件' }) as HTMLInputElement).disabled).toBe(false))
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '选择货物原件' }))
  fireEvent.click(await screen.findByText(code === 'CT1' ? 'CT1 · 2页' : 'IV1 · 1页', { selector: '.ant-select-item-option-content' }))
  await screen.findByLabelText('1行货物说明原文1')
}
async function fill(quantity = '40') {
  fireEvent.change(screen.getByLabelText('1行货物说明原文1'), { target: { value: 'Steel A' } })
  fireEvent.change(screen.getByLabelText('1行数量原文1'), { target: { value: quantity } })
  fireEvent.change(screen.getByLabelText('1行数量单位原文1'), { target: { value: 'MT' } })
  fireEvent.change(screen.getByLabelText('原件商品行数（不含合计）'), { target: { value: '1' } })
  fireEvent.mouseDown(screen.getByLabelText('是否已核读全部页面及商品范围'))
  fireEvent.click(await screen.findByText('已逐页核读全部商品'))
  fireEvent.mouseDown(screen.getByLabelText('商品表及附件范围'))
  fireEvent.click(await screen.findByText('原件未引用其他商品附件'))
  fireEvent.change(screen.getByLabelText('核读范围及理由（至少10字）'), { target: { value: '合成用例核读当前整份原件及全部商品，不计机器准确率' } })
}

describe('whole goods table original review', () => {
  it('requires explicit scope, retains exact decimal text and opens the selected cell page', async () => {
    const p = view(); render(p.element); await choose()
    expect(screen.getByText('尚未核读完毕')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '保存核读记录' }))
    await screen.findByText('请先核读全部页面', {}, { timeout: 10000 })
    expect(api.reviewGoods).not.toHaveBeenCalled()
    await fill('9,007,199,254,740,993.0100')
    fireEvent.change(screen.getByLabelText('1行数量页码1'), { target: { value: '2' } })
    const quantityCell = screen.getByLabelText('1行数量原文1').closest('fieldset')!
    fireEvent.click(within(quantityCell).getByRole('button', { name: '查看该格原件' }))
    expect(p.props.onSource).toHaveBeenCalledWith(expect.objectContaining({ doc_code: 'CT1', file: 'uploads/contract.pdf', page: 2, quote: '9,007,199,254,740,993.0100', verification: 'unknown' }))
    fireEvent.click(screen.getByRole('button', { name: '保存核读记录' }))
    await waitFor(() => expect(p.props.onSaved).toHaveBeenCalledTimes(1))
    const payload = vi.mocked(api.reviewGoods).mock.calls[0][1]
    expect(payload.input_digest).toBe(context.input_digest)
    expect(payload.file_sha256).toBe('b'.repeat(64))
    expect(payload.rows[0].value).toEqual({ description: 'Steel A', quantity: '9,007,199,254,740,993.0100', unit: 'MT' })
    expect(payload.rows[0].cells.quantity).toEqual([{ page: 2, quote: '9,007,199,254,740,993.0100' }])
    expect(payload.rows[0].value.unit_price).toBeUndefined()
  })

  it('keeps a rejected draft and distinguishes a committed record from a failed refresh', async () => {
    const p = view(); vi.mocked(api.reviewGoods).mockRejectedValueOnce(new Error('version conflict'))
    render(p.element); await choose(); await fill()
    fireEvent.click(screen.getByRole('button', { name: '保存核读记录' }))
    await screen.findByText(/核读未保存/)
    expect((screen.getByLabelText('1行数量原文1') as HTMLTextAreaElement).value).toBe('40')
    expect(p.props.onSaved).not.toHaveBeenCalled()
    p.props.onSaved.mockRejectedValueOnce(new Error('refresh unavailable'))
    fireEvent.click(screen.getByRole('button', { name: '保存核读记录' }))
    await screen.findByText(/核读记录已保存，但刷新未完成/)
    expect(api.reviewGoods).toHaveBeenCalledTimes(2)
  })

  it('does not apply an old-case context or enable editing a stale version', async () => {
    let resolve!: (value: GoodsReviewContext) => void
    vi.mocked(api.goodsReviewContext).mockImplementationOnce(() => new Promise(r => { resolve = r }))
    const p = view('OLD'); const mounted = render(p.element)
    mounted.rerender(<GoodsReviewDialog {...p.props} code="NEW" inputDigest={'d'.repeat(64)} />)
    await screen.findByText(/材料版本已变化/)
    resolve(context)
    await waitFor(() => expect((screen.getByRole('button', { name: '保存核读记录' }) as HTMLButtonElement).disabled).toBe(true))
    expect(screen.queryByLabelText('1行数量原文1')).toBeNull()
    expect(api.reviewGoods).not.toHaveBeenCalled()
  })

  it('preserves each document draft while switching the selected original', async () => {
    render(view().element); await choose()
    fireEvent.change(screen.getByLabelText('1行货物说明原文1'), { target: { value: 'Contract draft' } })
    await choose('IV1')
    expect((screen.getByLabelText('1行货物说明原文1') as HTMLTextAreaElement).value).toBe('')
    fireEvent.change(screen.getByLabelText('1行货物说明原文1'), { target: { value: 'Invoice draft' } })
    await choose('CT1')
    expect((screen.getByLabelText('1行货物说明原文1') as HTMLTextAreaElement).value).toBe('Contract draft')
    expect(api.reviewGoods).not.toHaveBeenCalled()
  })
})
