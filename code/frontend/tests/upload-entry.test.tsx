import { App } from 'antd'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import CreateTaskView from '@/views/CreateTaskView'
import { api } from '@/api'
import { useAuthStore } from '@/stores/auth'
import { readParseRun } from '@/parsing/runStorage'

const { navigate } = vi.hoisted(() => ({ navigate: vi.fn() }))
vi.mock('react-router-dom', async original => ({ ...await original<object>(), useNavigate: () => navigate }))
vi.mock('@/api', () => ({ api: {
  parseFiles: vi.fn(), submitTaskFiles: vi.fn(), resumeParseRun: vi.fn(), createTask: vi.fn(), searchCustomers: vi.fn(),
  materialSets: vi.fn().mockResolvedValue({ configured: true, sets: [{
    case_code: 'set_8', title: '第8套材料', focus: '跨境贸易融资', expected_documents: 7, available: true,
  }] }),
  materialDocuments: vi.fn(), materialDocumentBlob: vi.fn(),
} }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
// Match ordinary HTTP origins: getRandomValues exists, randomUUID does not.
beforeEach(() => {
  vi.stubGlobal('crypto', { getRandomValues: globalThis.crypto.getRandomValues.bind(globalThis.crypto) })
})
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals() })

describe('上传入口减法回归', () => {
  it('上传受理即打开真实任务，不等待解析或再次调用建单', async () => {
    vi.mocked(api.submitTaskFiles).mockResolvedValue({ run_id: 'd'.repeat(32), state: 'queued', task_code: '2031-0007' })
    const { container } = render(<App><CreateTaskView /></App>)
    const file = new File(['isolated synthetic bytes'], 'isolated.pdf')
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
    const button = screen.getByRole('button', { name: /上传并自动初审/ }) as HTMLButtonElement
    await waitFor(() => expect(button.disabled).toBe(false))
    fireEvent.click(button)
    await waitFor(() => expect(navigate).toHaveBeenCalledExactlyOnceWith('/tasks/2031-0007'))
    expect(api.parseFiles).not.toHaveBeenCalled()
    expect(api.resumeParseRun).not.toHaveBeenCalled()
    expect(api.createTask).not.toHaveBeenCalled()
    expect(api.submitTaskFiles).toHaveBeenCalledWith([file], expect.stringMatching(/^[a-f0-9]{32}$/))
  })

  it('响应丢失后同一批文件沿用同一上传受理编号', async () => {
    vi.mocked(api.submitTaskFiles).mockRejectedValueOnce(new Error('isolated lost response'))
      .mockResolvedValue({ run_id: 'e'.repeat(32), state: 'running', task_code: '2031-0008' })
    const { container } = render(<App><CreateTaskView /></App>)
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [new File(['synthetic'], 'isolated.pdf')] } })
    const button = screen.getByRole('button', { name: /上传并自动初审/ }) as HTMLButtonElement
    await waitFor(() => expect(button.disabled).toBe(false))
    fireEvent.click(button)
    await waitFor(() => expect(api.submitTaskFiles).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(button.className).not.toContain('ant-btn-loading'))
    fireEvent.click(button)
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('/tasks/2031-0008'))
    expect(api.submitTaskFiles).toHaveBeenCalledTimes(2)
    expect(vi.mocked(api.submitTaskFiles).mock.calls[0][1]).toMatch(/^[a-f0-9]{32}$/)
    expect(vi.mocked(api.submitTaskFiles).mock.calls[1]).toEqual(vi.mocked(api.submitTaskFiles).mock.calls[0])
    expect(api.createTask).not.toHaveBeenCalled()
  })

  it('统一后端状态：材料套字节和原文件名原样进入同一个上传入口（隔离合成）', async () => {
    const bytes = new Uint8Array([37, 80, 68, 70, 45, 0, 255, 10])
    vi.mocked(api.materialSets).mockResolvedValue({ configured: true, reason: '', sets: [{
      case_code: '08', title: '隔离合成第8套', focus: '字节透传验证', expected_documents: 1, available: true, reason: '',
    }] })
    vi.mocked(api.materialDocuments).mockResolvedValue({ case_code: '08', focus: '隔离', documents: [
      { index: 0, filename: '隔离合成原件.pdf', type_code: 'UNKNOWN' },
    ] })
    vi.mocked(api.materialDocumentBlob).mockResolvedValue(new Blob([bytes], { type: 'application/pdf' }))
    vi.mocked(api.submitTaskFiles).mockResolvedValue({ run_id: 'c'.repeat(32), state: 'queued' })
    render(<App><CreateTaskView /></App>)
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: '本机真实材料套' }))
    fireEvent.click(await screen.findByText('隔离合成第8套 · 1 份', { selector: '.ant-select-item-option-content' }))
    fireEvent.click(screen.getByRole('button', { name: '载入这套真实材料' }))
    await screen.findByText('隔离合成原件.pdf')
    fireEvent.click(screen.getByRole('button', { name: /上传并自动初审/ }))
    await waitFor(() => expect(api.submitTaskFiles).toHaveBeenCalledTimes(1))
    const [file] = vi.mocked(api.submitTaskFiles).mock.lastCall![0]
    expect(file.name).toBe('隔离合成原件.pdf')
    expect(file.type).toBe('application/pdf')
    const copied = await new Promise<ArrayBuffer>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(reader.result as ArrayBuffer)
      reader.onerror = reject
      reader.readAsArrayBuffer(file)
    })
    expect(new Uint8Array(copied)).toEqual(bytes)
    expect(api.materialDocumentBlob).toHaveBeenCalledExactlyOnceWith('08', 0)
    expect(api.parseFiles).not.toHaveBeenCalled()
    expect(api.createTask).not.toHaveBeenCalled()
  })

  it('后台接受上传后回待办，浏览器不再负责解析后建单', async () => {
    const runId = 'a'.repeat(32)
    let accept!: (value: Awaited<ReturnType<typeof api.submitTaskFiles>>) => void
    vi.mocked(api.submitTaskFiles).mockReturnValue(new Promise(resolve => { accept = resolve }))
    const { container } = render(<App><CreateTaskView /></App>)
    const file = new File(['test'], '贷款合同.pdf', { type: 'application/pdf' })
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
    const button = screen.getByRole('button', { name: /上传并自动初审/ }) as HTMLButtonElement
    await waitFor(() => expect(button.disabled).toBe(false))
    fireEvent.click(button)
    expect(await screen.findByText('正在上传材料，接收后将由后台继续解析和初审')).toBeTruthy()
    await act(async () => accept({ run_id: runId, state: 'queued' }))
    await waitFor(() => expect(navigate).toHaveBeenCalledWith('/dashboard'))
    expect(api.submitTaskFiles).toHaveBeenCalledWith([file], expect.stringMatching(/^[a-f0-9]{32}$/))
    expect(api.parseFiles).not.toHaveBeenCalled()
    expect(api.createTask).not.toHaveBeenCalled()
  })

  it('退出或离开后迟到的上传响应不跳转、不把编号写进新账号', async () => {
    const token = (name: string) => `synthetic.${btoa(JSON.stringify({ sub: name }))}.signature`
    useAuthStore.setState({ token: token('operator-one'), role: 'operator' })
    let accept!: (value: Awaited<ReturnType<typeof api.submitTaskFiles>>) => void
    vi.mocked(api.submitTaskFiles).mockReturnValue(new Promise(resolve => { accept = resolve }))
    const { container, unmount } = render(<App><CreateTaskView /></App>)
    fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [new File(['test'], '原件.pdf')] } })
    const button = screen.getByRole('button', { name: /上传并自动初审/ }) as HTMLButtonElement
    await waitFor(() => expect(button.disabled).toBe(false))
    fireEvent.click(button)
    unmount()
    useAuthStore.setState({ token: token('operator-two'), role: 'operator' })
    await act(async () => accept({ run_id: 'b'.repeat(32), state: 'queued' }))
    expect(navigate).not.toHaveBeenCalled()
    expect(readParseRun(token('operator-two'))).toBe('')
    expect(api.createTask).not.toHaveBeenCalled()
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
