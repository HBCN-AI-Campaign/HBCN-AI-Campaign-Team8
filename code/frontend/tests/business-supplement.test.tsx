import { App } from 'antd'
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import type { MessageInstance } from 'antd/es/message/interface'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SupplementDocuments from '../src/business-review/SupplementDocuments'
import { useSupplement } from '../src/views/task-object/hooks/useSupplement'
import { api } from '../src/api'
import type { DocumentOut, ParseResult, SupplementDocumentInput, TaskDetail } from '../src/types'

vi.mock('../src/api', async importOriginal => ({
  ...await importOriginal<typeof import('../src/api')>(),
  api: { parseFiles: vi.fn(), businessReview: vi.fn(), supplementTask: vi.fn(), taskDetail: vi.fn() },
}))
const parsed: ParseResult = {
  suggested_task_code: 'test', suggested_borrower: '', suggested_currency: '', suggested_amount: null, parse_run_id: 'receipt',
  documents: [{ doc_code: 'PAYMENT_INSTRUCTION-01', type_code: 'PAYMENT_INSTRUCTION', type_label: '支付指令',
    source_filename: '新支付指令.pdf', pdf_file: 'uploads/test/incoming.pdf', fields: [
      { key: 'amount', label: '金额', value: '12000000.00', kind: 'currency', confidence: .9, status: 'accepted', source: { page: 1, bbox: [.1, .1, .5, .2] } },
    ] }],
}
const messages = { info: vi.fn(), error: vi.fn(), success: vi.fn(), warning: vi.fn() } as unknown as MessageInstance
beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.businessReview).mockResolvedValue({ status: 'needs_review', is_current: true,
    input_hash: 'before', current_input_digest: 'before', findings: [], decision_model: { status: 'completed', threshold: .9 }, advisories: {} })
})

describe('real supplement workflow', () => {
  it('批量上传自动识别并携带实际回执，但不自动提交审核', async () => {
    let finish!: (value: ParseResult) => void
    vi.mocked(api.parseFiles).mockReturnValue(new Promise(resolve => { finish = resolve }))
    const onChange = vi.fn()
    const view = render(<App><SupplementDocuments code="CASE" existing={[]} disabled={false}
      onChange={onChange} onBusy={vi.fn()} onSource={vi.fn()} autoParse /></App>)
    const first = new File(['first synthetic bytes'], '支付指令.pdf', { type: 'application/pdf' })
    const second = new File(['second synthetic bytes'], '运单.pdf', { type: 'application/pdf' })
    fireEvent.change(view.container.querySelector('input[type="file"]')!, { target: { files: [first, second] } })
    await waitFor(() => expect(api.parseFiles).toHaveBeenCalledTimes(1), { timeout: 10000 })
    const secondDocument = { ...parsed.documents[0], doc_code: 'WAYBILL-01', type_code: 'WAYBILL', source_filename: '运单.pdf', pdf_file: 'uploads/test/second.pdf', fields: [] }
    await act(async () => finish({ ...parsed, documents: [parsed.documents[0], secondDocument] }))
    expect(api.parseFiles).toHaveBeenCalledTimes(1)
    expect(vi.mocked(api.parseFiles).mock.calls[0][0]).toEqual([first, second])
    expect(api.supplementTask).not.toHaveBeenCalled()
    await waitFor(() => expect(onChange).toHaveBeenLastCalledWith([
      expect.objectContaining({ parse_run_id: 'receipt', doc_code: 'PAYMENT_INSTRUCTION-01', fields: { amount: '12000000.00' }, replaces_doc_code: null }),
      expect.objectContaining({ parse_run_id: 'receipt', doc_code: 'WAYBILL-01', fields: {}, replaces_doc_code: null }),
    ]))
  })

  it('replacement entry binds the selected current document rather than the uploaded filename', async () => {
    vi.mocked(api.parseFiles).mockResolvedValue(parsed)
    const onChange = vi.fn()
    const target: DocumentOut = { id: 22, doc_code: 'PI-CURRENT-22', type_code: 'PAYMENT_INSTRUCTION', fields: {} }
    const view = render(<App><SupplementDocuments code="CASE" existing={[target]} replacementTarget={target}
      disabled={false} onChange={onChange} onBusy={vi.fn()} onSource={vi.fn()} autoParse /></App>)
    fireEvent.change(view.container.querySelector('input[type="file"]')!, { target: {
      files: [new File(['synthetic replacement bytes'], 'unrelated filename.pdf', { type: 'application/pdf' })],
    } })
    await waitFor(() => expect(api.parseFiles).toHaveBeenCalledTimes(1), { timeout: 10000 })
    await waitFor(() => expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({
      doc_code: 'PAYMENT_INSTRUCTION-01', replaces_doc_code: 'PI-CURRENT-22', parse_run_id: 'receipt',
    })]), { timeout: 10000 })
    expect(api.supplementTask).not.toHaveBeenCalled()
  })

  it('切换任务后不把旧解析提交给新任务', async () => {
    let finish!: (value: ParseResult) => void
    vi.mocked(api.parseFiles).mockReturnValue(new Promise(resolve => { finish = resolve }))
    const onChange = vi.fn(), onBusy = vi.fn(), onSource = vi.fn()
    const view = render(<App><SupplementDocuments code="OLD" existing={[]} disabled={false}
      onChange={onChange} onBusy={onBusy} onSource={onSource} autoParse /></App>)
    fireEvent.change(view.container.querySelector('input[type="file"]')!, { target: { files: [new File(['synthetic'], '支付.pdf')] } })
    await waitFor(() => expect(api.parseFiles).toHaveBeenCalledTimes(1), { timeout: 10000 })
    view.rerender(<App><SupplementDocuments code="NEW" existing={[]} disabled={false}
      onChange={onChange} onBusy={onBusy} onSource={onSource} autoParse /></App>)
    await act(async () => finish(parsed))
    expect(onChange).toHaveBeenLastCalledWith([])
  })

  it('确认提交使用批次版本并阻止同步重入，提交不重复识别', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ status: 'needs_review', is_current: true,
      current_input_digest: 'material-digest', current_supplement_digest: 'batch-digest',
      findings: [], decision_model: { status: 'completed', threshold: .9 }, advisories: {} })
    let finish!: (value: never) => void
    vi.mocked(api.supplementTask).mockReturnValue(new Promise(resolve => { finish = resolve }))
    vi.mocked(api.taskDetail).mockResolvedValue({ task_code: 'CASE' } as TaskDetail)
    const submitted = vi.fn()
    const { result } = renderHook(() => useSupplement('CASE', vi.fn(), messages, submitted, 'batch-digest'))
    await waitFor(() => expect(result.current.inputDigest).toBe('batch-digest'))
    const docs: SupplementDocumentInput[] = [{ doc_code: 'PI1', type_code: 'PAYMENT_INSTRUCTION', parse_run_id: 'receipt', fields: {} }]
    let first!: Promise<void>
    act(() => { first = result.current.doSupplement(docs); void result.current.doSupplement(docs) })
    expect(api.supplementTask).toHaveBeenCalledTimes(1)
    expect(api.supplementTask).toHaveBeenCalledWith('CASE', expect.objectContaining({ documents: docs, input_digest: 'batch-digest' }))
    await act(async () => { finish({ task_code: 'CASE' } as never); await first })
    expect(submitted).toHaveBeenCalledTimes(1)
  })
  it('缺少当前材料摘要时不以历史审核hash代替版本检查', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ status: 'needs_review', is_current: false,
      input_hash: 'old-review', findings: [], decision_model: { status: 'pending', threshold: .9 }, advisories: {} })
    const { result } = renderHook(() => useSupplement('CASE', vi.fn(), messages, undefined, ''))
    expect(result.current.inputDigest).toBe('')
    await act(async () => result.current.doSupplement())
    expect(api.supplementTask).not.toHaveBeenCalled()
  })
  it('说明可空，仍携带当前版本提交补件', async () => {
    vi.mocked(api.supplementTask).mockResolvedValue({ task_code: 'CASE' } as never)
    vi.mocked(api.taskDetail).mockResolvedValue({ task_code: 'CASE' } as TaskDetail)
    const { result } = renderHook(() => useSupplement('CASE', vi.fn(), messages, undefined, 'before'))
    await waitFor(() => expect(result.current.inputDigest).toBe('before'))
    await act(async () => result.current.doSupplement())
    expect(api.supplementTask).toHaveBeenCalledWith('CASE', expect.objectContaining({ note: '', input_digest: 'before' }))
  })
  it('已知材料零字段不阻止带回执提交，仍展示原件', async () => {
    vi.mocked(api.parseFiles).mockResolvedValue({ ...parsed, documents: [{ ...parsed.documents[0], fields: [] }] })
    const onChange = vi.fn()
    const view = render(<App><SupplementDocuments code="CASE" existing={[]} disabled={false}
      onChange={onChange} onBusy={vi.fn()} onSource={vi.fn()} /></App>)
    fireEvent.change(view.container.querySelector('input[type="file"]')!, { target: {
      files: [new File(['synthetic'], '支付指令.pdf', { type: 'application/pdf' })],
    } })
    await waitFor(() => expect((screen.getByRole('button', { name: '识别补充文件' }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: '识别补充文件' }))
    await waitFor(() => expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({ parse_run_id: 'receipt', fields: {} })]))
  })
  it('uploads actual bytes, binds the receipt and lets the operator choose a replacement', async () => {
    vi.mocked(api.parseFiles).mockResolvedValue(parsed)
    const onChange = vi.fn(), onBusy = vi.fn()
    const existing: DocumentOut[] = [{ id: 1, doc_code: 'PI1', type_code: 'PAYMENT_INSTRUCTION', fields: {} }]
    const view = render(<App><SupplementDocuments code="CASE" existing={existing} disabled={false}
      onChange={onChange} onBusy={onBusy} onSource={vi.fn()} /></App>)
    const file = new File(['original PDF bytes'], '新支付指令.pdf', { type: 'application/pdf' })
    fireEvent.change(view.container.querySelector('input[type="file"]')!, { target: { files: [file] } })
    await waitFor(() => expect((screen.getByRole('button', { name: '识别补充文件' }) as HTMLButtonElement).disabled).toBe(false))
    expect(onBusy).toHaveBeenLastCalledWith(true)
    fireEvent.click(screen.getByRole('button', { name: '识别补充文件' }))
    await waitFor(() => expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({ parse_run_id: 'receipt', pdf_file: 'uploads/test/incoming.pdf', replaces_doc_code: null })]))
    expect(vi.mocked(api.parseFiles).mock.calls[0][0][0]).toBe(file)
    fireEvent.click(screen.getByText('新支付指令.pdf · 支付指令'))
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: '新支付指令.pdf补件方式' }))
    fireEvent.click(await screen.findByText('替换 PI1'))
    await waitFor(() => expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({ replaces_doc_code: 'PI1', fields: { amount: '12000000.00' } })]))
    expect(onBusy).toHaveBeenLastCalledWith(false)
  })

  it('keeps submission blocked when a selected file has not produced a valid parsing result', async () => {
    vi.mocked(api.parseFiles).mockRejectedValue(new Error('OCR unavailable'))
    const onChange=vi.fn(),onBusy=vi.fn()
    const view=render(<App><SupplementDocuments code="CASE" existing={[]} disabled={false}
      onChange={onChange} onBusy={onBusy} onSource={vi.fn()} /></App>)
    fireEvent.change(view.container.querySelector('input[type="file"]')!, { target: { files: [new File(['PDF'], '补件.pdf', { type: 'application/pdf' })] } })
    await waitFor(() => expect(onBusy).toHaveBeenLastCalledWith(true))
    fireEvent.click(screen.getByRole('button', { name: '识别补充文件' }))
    await screen.findByText('补件文件识别未完成，本次补件尚未提交')
    expect(screen.getByText('OCR unavailable')).toBeTruthy()
    expect(onChange).toHaveBeenLastCalledWith([])
    expect(onBusy).toHaveBeenLastCalledWith(true)
  })

  it('submits versioned parsed documents and preserves the draft after a rejected save', async () => {
    vi.mocked(api.supplementTask).mockRejectedValue(new Error('stale'))
    const fresh = { task_code: 'CASE' } as TaskDetail
    vi.mocked(api.taskDetail).mockResolvedValue(fresh)
    const refresh = vi.fn()
    const { result } = renderHook(() => useSupplement('CASE', refresh, messages, undefined, 'before'))
    await waitFor(() => expect(result.current.inputDigest).toBe('before'))
    const docs: SupplementDocumentInput[] = [{ doc_code: 'PAYMENT_INSTRUCTION-01', type_code: 'PAYMENT_INSTRUCTION',
      pdf_file: 'uploads/test/incoming.pdf', parse_run_id: 'receipt', replaces_doc_code: 'PI1', fields: { amount: '12000000.00' } }]
    act(() => { result.current.setSuppNote('已补充实际支付原件并核对金额供再次审核'); result.current.setSuppDocuments(docs) })
    await act(async () => result.current.doSupplement())
    expect(api.supplementTask).toHaveBeenCalledWith('CASE', expect.objectContaining({ input_digest: 'before', documents: docs }))
    expect(result.current.suppDocuments).toEqual(docs)
    expect(result.current.suppNote).toContain('已补充实际')
    expect(api.supplementTask).toHaveBeenCalledTimes(1)
    expect(api.taskDetail).toHaveBeenCalledWith('CASE')
    expect(refresh).toHaveBeenCalledWith(fresh, false)
    expect(result.current.inputDigest).toBe('before')
  })

  it('clears drafts between cases and does not accept a late response from the old case', async () => {
    let finish!: (v: TaskDetail) => void
    vi.mocked(api.supplementTask).mockResolvedValue({ task_code: 'OLD' } as never)
    vi.mocked(api.taskDetail).mockReturnValue(new Promise(resolve => { finish = resolve }))
    const refresh = vi.fn()
    const { result, rerender } = renderHook(({ code }) => useSupplement(code, refresh, messages, undefined,
      code === 'OLD' ? 'before' : 'new-materials'), { initialProps: { code: 'OLD' } })
    await waitFor(() => expect(result.current.inputDigest).toBe('before'))
    act(() => result.current.setSuppNote('旧案件已核对材料需要审核人员重新复核'))
    let pending!: Promise<void>
    act(() => { pending = result.current.doSupplement() })
    await waitFor(() => expect(api.taskDetail).toHaveBeenCalledWith('OLD'))
    rerender({ code: 'NEW' })
    await act(async () => { finish({ task_code: 'OLD' } as TaskDetail); await pending })
    expect(result.current.suppNote).toBe('')
    expect(refresh).not.toHaveBeenCalled()
  })

  it('识别未完成时即使提供回执也不能提前提交', async () => {
    const { result } = renderHook(() => useSupplement('CASE', vi.fn(), messages, undefined, 'before'))
    act(() => result.current.setParsing(true))
    await act(async () => result.current.doSupplement([{ doc_code: 'PI1', type_code: 'PAYMENT_INSTRUCTION', parse_run_id: 'receipt', fields: {} }]))
    expect(api.supplementTask).not.toHaveBeenCalled()
  })

  it('仅更正原有字段也等确认提交，保留布尔类型且不启动解析', async () => {
    vi.mocked(api.supplementTask).mockResolvedValue({ task_code: 'CASE' } as never)
    vi.mocked(api.taskDetail).mockResolvedValue({ task_code: 'CASE' } as TaskDetail)
    const { result } = renderHook(() => useSupplement('CASE', vi.fn(), messages, undefined, 'before'))
    act(() => { result.current.setField('PI1', 'amount', '13.00'); result.current.setField('PI1', 'signed', false) })
    expect(api.supplementTask).not.toHaveBeenCalled()
    await act(async () => result.current.doSupplement())
    expect(api.supplementTask).toHaveBeenCalledWith('CASE', expect.objectContaining({ documents: [],
      field_updates: [{ doc_code: 'PI1', field_key: 'amount', value: '13.00' }, { doc_code: 'PI1', field_key: 'signed', value: false }] }))
    expect(api.parseFiles).not.toHaveBeenCalled()
  })

  it('上传识别后等确认，失败保留回执和修改，再提交不重复OCR', async () => {
    vi.mocked(api.parseFiles).mockResolvedValue(parsed)
    vi.mocked(api.supplementTask).mockRejectedValueOnce(new Error('synthetic lost response')).mockResolvedValue({ task_code: 'CASE' } as never)
    vi.mocked(api.taskDetail).mockResolvedValue({ task_code: 'CASE' } as TaskDetail)
    function Workflow() {
      const supp = useSupplement('CASE', vi.fn(), messages, undefined, 'before')
      return <><SupplementDocuments code="CASE" existing={[{ id: 1, doc_code: 'PI1', type_code: 'PAYMENT_INSTRUCTION', fields: {} }]}
        disabled={supp.supping} autoParse onChange={supp.setSuppDocuments} onBusy={supp.setParsing} onSource={vi.fn()} />
        <button disabled={supp.parsing || supp.supping} onClick={() => void supp.doSupplement()}>保存材料与说明</button></>
    }
    const view = render(<App><Workflow /></App>)
    fireEvent.change(view.container.querySelector('input[type="file"]')!, { target: { files: [new File(['synthetic'], '新支付指令.pdf')] } })
    await screen.findByText('识别完成，共 1 份补件单据，尚未保存', {}, { timeout: 10000 })
    expect(api.supplementTask).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText('新支付指令.pdf · 支付指令'))
    fireEvent.change(screen.getByLabelText('金额'), { target: { value: '13.01' } })
    fireEvent.mouseDown(screen.getByRole('combobox', { name: '新支付指令.pdf补件方式' }))
    fireEvent.click(await screen.findByText('替换 PI1'))
    await waitFor(() => expect((screen.getByText('保存材料与说明') as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByText('保存材料与说明'))
    await waitFor(() => expect(messages.warning).toHaveBeenCalled())
    expect(api.supplementTask).toHaveBeenLastCalledWith('CASE', expect.objectContaining({ input_digest: 'before',
      documents: [expect.objectContaining({ replaces_doc_code: 'PI1', parse_run_id: 'receipt', fields: { amount: '13.01' } })] }))
    fireEvent.click(screen.getByText('保存材料与说明'))
    await waitFor(() => expect(messages.success).toHaveBeenCalledWith('材料已保存，原审核结果待更新；可在审核页发起重审'))
    expect(vi.mocked(api.supplementTask).mock.calls[1][1]).toEqual(vi.mocked(api.supplementTask).mock.calls[0][1])
    expect(api.supplementTask).toHaveBeenCalledTimes(2)
    expect(api.parseFiles).toHaveBeenCalledTimes(1)
  })

  it('共用页面材料摘要，不读取审核GET；现有草稿不被轮询换版', async () => {
    const { result, rerender } = renderHook(({ digest }) => useSupplement('CASE', vi.fn(), messages, undefined, digest),
      { initialProps: { digest: 'version-1' } })
    await waitFor(() => expect(result.current.inputDigest).toBe('version-1'))
    act(() => result.current.setSuppNote('isolated synthetic draft'))
    rerender({ digest: 'version-2' })
    expect(result.current.inputDigest).toBe('version-1')
    expect(result.current.suppNote).toBe('isolated synthetic draft')
    expect(api.businessReview).not.toHaveBeenCalled()
  })
})
