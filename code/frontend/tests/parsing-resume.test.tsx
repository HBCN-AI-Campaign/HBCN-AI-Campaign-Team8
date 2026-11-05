import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CreateTaskView from '@/views/CreateTaskView'
import { api } from '@/api'
import type { ParseResult } from '@/types'

const { navigate, pdfViewer } = vi.hoisted(() => ({ navigate: vi.fn(), pdfViewer: vi.fn((_: unknown) => null) }))
vi.mock('react-router-dom', async importOriginal => ({ ...await importOriginal<object>(), useNavigate: () => navigate }))
vi.mock('@/api', () => ({ api: { resumeParseRun: vi.fn(), parseFiles: vi.fn(), submitTaskFiles: vi.fn(), createTask: vi.fn(), searchCustomers: vi.fn(), materialSets: vi.fn().mockResolvedValue({ sets: [] }) } }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: (props: unknown) => pdfViewer(props) }))
afterEach(() => { cleanup(); vi.clearAllMocks(); window.history.replaceState({}, '', '/') })

const runId = '4a1b94290edf4c82b1d5fd2cf030f2e8'
const result: ParseResult = {
  suggested_task_code: 'preview', suggested_borrower: '隔离测试主体', suggested_currency: 'CNY',
  suggested_amount: '12000000.00', suggested_customer_no: 'TEST-8', suggested_customer_name: '测试客户',
  parse_run_id: runId, status: 'needs_review', documents: [{
    doc_code: 'WAYBILL-01', type_code: 'WAYBILL', type_label: '运单', source_filename: '运单.pdf',
    pdf_file: 'uploads/test/test.pdf', status: 'needs_review', fields: [
      { key: 'net_weight', label: '净重', kind: 'number', confidence: 0, value: null, status: 'needs_review' },
      { key: 'weight_unit', label: '重量单位', kind: 'text', confidence: 0, value: null, status: 'needs_review' },
    ],
  }],
}

describe('可选解析后的字段核实', () => {
  it('恢复解析记录中缺少BBox仍可从字段行打开真实原件', async () => {
    window.history.replaceState({}, '', `/?run=${runId}`)
    vi.mocked(api.resumeParseRun).mockResolvedValue({ ...result, documents: [{ ...result.documents[0], fields: [result.documents[0].fields[0]] }] })
    render(<App><CreateTaskView /></App>)
    const open = await screen.findByRole('button', { name: /看原文/ })
    fireEvent.click(open)
    await waitFor(() => expect(pdfViewer).toHaveBeenLastCalledWith(expect.objectContaining({
      visible: true, source: expect.objectContaining({ pdf_file: 'uploads/test/test.pdf', doc_code: 'WAYBILL-01', page: undefined, bbox: undefined }),
    })))
  })
  it('更正已识别字段允许空说明提交并保留原始值', async () => {
    const accepted: ParseResult = { ...result, documents: [{ ...result.documents[0], fields: [
      { key: 'net_weight', label: '净重', kind: 'number', confidence: .99, value: '89.85', status: 'accepted' },
    ] }] }
    vi.mocked(api.parseFiles).mockResolvedValue(accepted)
    vi.mocked(api.createTask).mockResolvedValue({ task_code: '2026-CORRECTED' } as Awaited<ReturnType<typeof api.createTask>>)
    const { container } = render(<App><CreateTaskView /></App>)
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [new File(['synthetic'], '运单.pdf')] } })
    await waitFor(() => expect((screen.getByRole('button', { name: /解析后查看/ }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: /解析后查看/ }))
    const input = await screen.findByLabelText('净重')
    const next = screen.getByRole('button', { name: /保存任务/ }) as HTMLButtonElement
    fireEvent.change(input, { target: { value: '89.86' } })
    expect(next.disabled).toBe(false)
    expect(screen.getAllByText('已更正（说明可空，保存留痕）').length).toBeGreaterThan(0)
    expect(screen.queryByText('已识别')).toBeNull()
    expect(api.createTask).not.toHaveBeenCalled()
    fireEvent.change(input, { target: { value: '89.85' } })
    expect(next.disabled).toBe(false)
    fireEvent.change(input, { target: { value: '89.86' } })
    expect(next.disabled).toBe(false)
    fireEvent.click(next)
    await waitFor(() => expect(api.createTask).toHaveBeenCalledWith(expect.objectContaining({ documents: [expect.objectContaining({
      fields: { net_weight: '89.86' }, field_confirmations: { net_weight: '' },
    })] })))
    expect(accepted.documents[0].fields[0]).toMatchObject({ value: '89.85', status: 'accepted' })
  })

  it('解析后提交人工核实，其他未决字段明确保留', async () => {
    vi.mocked(api.parseFiles).mockResolvedValue({ ...result, suggested_amount: '90071992547409.93' })
    vi.mocked(api.createTask).mockResolvedValue({ task_code: '2026-TEST' } as Awaited<ReturnType<typeof api.createTask>>)
    const { container } = render(<App><CreateTaskView /></App>)
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [new File(['synthetic'], '运单.pdf')] } })
    await waitFor(() => expect((screen.getByRole('button', { name: /解析后查看/ }) as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(screen.getByRole('button', { name: /解析后查看/ }))
    await screen.findByLabelText('净重')
    expect((screen.getByLabelText('任务提款金额') as HTMLInputElement).value).toBe('90071992547409.93')
    fireEvent.change(screen.getByLabelText('任务提款金额'), { target: { value: '90071992547409.95' } })
    expect(api.resumeParseRun).not.toHaveBeenCalled()
    fireEvent.change(screen.getByLabelText('净重'), { target: { value: '89.860' } })
    fireEvent.change(screen.getByLabelText('净重核实说明'), { target: { value: '对照原件第1页净重，单位仍待核实' } })
    expect((screen.getByLabelText('任务提款金额') as HTMLInputElement).value).toBe('90071992547409.95')
    expect(screen.queryByText('确认识别结果无误？')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /保存任务/ }))
    await waitFor(() => expect(api.createTask).toHaveBeenCalledWith(expect.objectContaining({
      drawdown_amount: '90071992547409.95',
      documents: [expect.objectContaining({ parse_run_id: runId,
        fields: { net_weight: '89.86', weight_unit: null },
        field_confirmations: { net_weight: '对照原件第1页净重，单位仍待核实' },
      })],
    })))
    expect(navigate).toHaveBeenCalledWith('/tasks/2026-TEST')
  })

  it('快捷入口只提交原件，由后台解析和保存，不在浏览器重新计算金额', async () => {
    vi.mocked(api.submitTaskFiles).mockResolvedValue({ run_id: runId, state: 'queued' })
    const { container } = render(<App><CreateTaskView /></App>)
    const file = new File(['synthetic'], 'synthetic.pdf', { type: 'application/pdf' })
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
    const upload = screen.getByRole('button', { name: /上传并自动初审/ }) as HTMLButtonElement
    await waitFor(() => expect(upload.disabled).toBe(false))
    fireEvent.click(upload)
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('/dashboard'))
    expect(api.submitTaskFiles).toHaveBeenCalledWith([file], expect.stringMatching(/^[a-f0-9]{32}$/))
    expect(api.parseFiles).not.toHaveBeenCalled()
    expect(api.createTask).not.toHaveBeenCalled()
  })
})
