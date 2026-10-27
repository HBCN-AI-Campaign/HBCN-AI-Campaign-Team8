import { App } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CreateTaskView from '@/views/CreateTaskView'
import { api } from '@/api'

vi.mock('react-router-dom', async original => ({ ...await original<object>(), useNavigate: () => vi.fn() }))
vi.mock('@/api', () => ({ api: {
  parseFiles: vi.fn(), resumeParseRun: vi.fn(), createTask: vi.fn(), searchCustomers: vi.fn(),
  materialSets: vi.fn().mockResolvedValue({ configured: true, sets: [{
    case_code: 'set_8', title: '第8套材料', focus: '跨境贸易融资', expected_documents: 7, available: true,
  }] }),
} }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
afterEach(() => { cleanup(); vi.clearAllMocks() })

describe('上传入口减法回归', () => {
  it('解析结束后显示保存与首次初审等待说明，并保留真实解析编号', async () => {
    const runId = 'a'.repeat(32)
    let finishParse!: (value: Awaited<ReturnType<typeof api.parseFiles>>) => void
    vi.mocked(api.parseFiles).mockReturnValue(new Promise(resolve => { finishParse = resolve }))
    vi.mocked(api.createTask).mockReturnValue(new Promise(() => {}))
    const { container } = render(<App><CreateTaskView /></App>)
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [new File(['test'], '贷款合同.pdf', { type: 'application/pdf' })] } })
    const button = screen.getByRole('button', { name: /上传并自动初审/ }) as HTMLButtonElement
    await waitFor(() => expect(button.disabled).toBe(false))
    fireEvent.click(button)
    expect(await screen.findByText('材料已提交，正在排队解析')).toBeTruthy()
    expect(screen.queryByText(/正在保存任务并执行首次AI初审/)).toBeNull()
    await act(async () => finishParse({ parse_run_id: runId, status: 'needs_review', suggested_task_code: 'test', suggested_borrower: '', suggested_currency: '', suggested_amount: null, documents: [{ doc_code: 'F1', type_code: 'FACILITY_LETTER', type_label: '贷款合同', source_filename: '贷款合同.pdf', fields: [] }] }))
    expect(await screen.findByText('正在保存任务并执行首次AI初审，期间请勿重复提交；解析编号已保留')).toBeTruthy()
    expect(screen.getByText(`解析任务编号：${runId}`)).toBeTruthy()
    expect(api.createTask).toHaveBeenCalledTimes(1)
    expect(screen.queryByText('材料已提交，正在排队解析')).toBeNull()
  })

  it('只显示 Upload 自带的一份文件清单，加入和移除文件不改原始 File.name', async () => {
    vi.mocked(api.materialSets).mockResolvedValue({ configured: true, sets: [{ case_code: 'set_8', title: '第8套材料', focus: '跨境贸易融资', expected_documents: 7, available: true }] })
    const { container } = render(<App><CreateTaskView /></App>)
    await screen.findByRole('combobox', { name: '本机真实材料套' })
    const first = new File(['first'], '贷款合同-原件.pdf', { type: 'application/pdf' })
    const second = new File(['second'], '提款指令-原件.pdf', { type: 'application/pdf' })
    const chooser = container.querySelector('input[type="file"]')!
    fireEvent.change(chooser, { target: { files: [first, second] } })
    await waitFor(() => expect(screen.getByText('贷款合同-原件.pdf')).toBeTruthy())
    expect(screen.getByText('提款指令-原件.pdf')).toBeTruthy()
    expect(container.querySelectorAll('.ant-upload-list').length).toBe(1)
    expect(screen.queryByText('材料与原始文件名')).toBeNull()
    const remove = container.querySelector('.ant-upload-list-item-action') as HTMLButtonElement
    fireEvent.click(remove)
    await waitFor(() => expect(screen.queryByText('贷款合同-原件.pdf')).toBeNull())
    expect(screen.getByText('提款指令-原件.pdf')).toBeTruthy()
    expect(first.name).toBe('贷款合同-原件.pdf')
  })

  it('套次说明只出现一次，主按钮走自动初审，恢复入口默认收起', async () => {
    vi.mocked(api.materialSets).mockResolvedValue({ configured: true, sets: [{ case_code: 'set_8', title: '第8套材料', focus: '跨境贸易融资', expected_documents: 7, available: true }] })
    const { container } = render(<App><CreateTaskView /></App>)
    const picker = await screen.findByRole('combobox', { name: '本机真实材料套' })
    fireEvent.mouseDown(picker)
    fireEvent.click(await screen.findByText('第8套材料 · 7 份', { selector: '.ant-select-item-option-content' }))
    fireEvent.click(screen.getByRole('button', { name: '载入这套真实材料' }))
    await screen.findByText('第8套材料 · 跨境贸易融资')
    expect(screen.getAllByText('第8套材料 · 跨境贸易融资').length).toBe(1)
    expect(screen.getByRole('button', { name: /上传并自动初审/ })).toBeTruthy()
    expect(screen.getByText('恢复已有解析（次级入口）')).toBeTruthy()
    expect(screen.queryByLabelText('解析任务编号')).toBeNull()
    fireEvent.click(screen.getByText('恢复已有解析（次级入口）'))
    expect(screen.getByLabelText('解析任务编号')).toBeTruthy()
    expect(container.querySelectorAll('.ant-steps').length).toBe(0)
    expect(api.parseFiles).not.toHaveBeenCalled()
  })
})
