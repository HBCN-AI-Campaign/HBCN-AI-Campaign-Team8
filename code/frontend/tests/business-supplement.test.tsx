import { App } from 'antd'
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import type { MessageInstance } from 'antd/es/message/interface'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import SupplementDocuments from '../src/business-review/SupplementDocuments'
import { useSupplement } from '../src/views/task-object/hooks/useSupplement'
import { api } from '../src/api'
import type { DocumentOut, ParseResult, SupplementDocumentInput, TaskDetail } from '../src/types'

vi.mock('../src/api', () => ({ api: { parseFiles: vi.fn(), businessReview: vi.fn(), supplementTask: vi.fn(), taskDetail: vi.fn() } }))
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
  it('缺少当前材料摘要时不以历史审核hash代替版本检查', async () => {
    vi.mocked(api.businessReview).mockResolvedValue({ status: 'needs_review', is_current: false,
      input_hash: 'old-review', findings: [], decision_model: { status: 'pending', threshold: .9 }, advisories: {} })
    const { result } = renderHook(() => useSupplement('CASE', vi.fn(), messages))
    await waitFor(() => expect(messages.error).toHaveBeenCalledWith('未取得当前材料版本，暂不能提交补件；请刷新后再操作。'))
    expect(result.current.inputDigest).toBe('')
    await act(async () => result.current.doSupplement())
    expect(api.supplementTask).not.toHaveBeenCalled()
  })
  it('说明可空，仍携带当前版本提交补件', async () => {
    vi.mocked(api.supplementTask).mockResolvedValue({ task_code: 'CASE' } as never)
    vi.mocked(api.taskDetail).mockResolvedValue({ task_code: 'CASE' } as TaskDetail)
    const { result } = renderHook(() => useSupplement('CASE', vi.fn(), messages))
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
    await screen.findByText('文件识别未完成，请检查服务后重试；本次补件尚未提交。')
    expect(onChange).toHaveBeenLastCalledWith([])
    expect(onBusy).toHaveBeenLastCalledWith(true)
  })

  it('submits versioned parsed documents and preserves the draft after a rejected save', async () => {
    vi.mocked(api.supplementTask).mockRejectedValue(new Error('stale'))
    const fresh = { task_code: 'CASE' } as TaskDetail
    vi.mocked(api.taskDetail).mockResolvedValue(fresh)
    const refresh = vi.fn()
    const { result } = renderHook(() => useSupplement('CASE', refresh, messages))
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
    expect(refresh).toHaveBeenCalledWith(fresh)
    expect(result.current.inputDigest).toBe('before')
  })

  it('clears drafts between cases and does not accept a late response from the old case', async () => {
    let finish!: (v: TaskDetail) => void
    vi.mocked(api.supplementTask).mockResolvedValue({ task_code: 'OLD' } as never)
    vi.mocked(api.taskDetail).mockReturnValue(new Promise(resolve => { finish = resolve }))
    const refresh = vi.fn()
    const { result, rerender } = renderHook(({ code }) => useSupplement(code, refresh, messages), { initialProps: { code: 'OLD' } })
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
})
