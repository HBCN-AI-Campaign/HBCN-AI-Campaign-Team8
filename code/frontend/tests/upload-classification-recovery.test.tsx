import { App } from 'antd'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import CreateTaskView from '@/views/CreateTaskView'
import { api } from '@/api'

const { navigate } = vi.hoisted(() => ({ navigate: vi.fn() }))
vi.mock('react-router-dom', async original => ({ ...await original<object>(), useNavigate: () => navigate }))
vi.mock('@/api', async original => ({ ...await original<object>(), api: {
  submitTaskFiles: vi.fn(), resumeParseRun: vi.fn(), searchCustomers: vi.fn(),
} }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))

beforeEach(() => {
  vi.stubGlobal('crypto', { getRandomValues: globalThis.crypto.getRandomValues.bind(globalThis.crypto) })
})
afterEach(() => { vi.clearAllMocks(); vi.unstubAllGlobals() })

function uploadFiles() {
  const view = render(<App><CreateTaskView /></App>)
  for (const [label, value] of [['本次客户号', 'TEST'], ['本次客户中文名称', '隔离客户'], ['本次客户英文名称', 'Synthetic Customer']]) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } })
  }
  const files = [new File(['synthetic contract'], 'same.pdf'), new File(['synthetic other'], 'same.pdf')]
  fireEvent.change(view.container.querySelector('input[type="file"]')!, { target: { files } })
  return { ...view, files }
}

it('默认自动分类即可上传，不要求打开可选类别或填写依据', async () => {
  vi.mocked(api.submitTaskFiles).mockResolvedValue({ run_id: 'a'.repeat(32), state: 'queued' })
  const { files } = uploadFiles()
  const button = screen.getByRole('button', { name: /上传并识别材料关联/ }) as HTMLButtonElement
  await waitFor(() => expect(button.disabled).toBe(false))
  fireEvent.click(button)
  await waitFor(() => expect(api.submitTaskFiles).toHaveBeenCalledTimes(1))
  expect(vi.mocked(api.submitTaskFiles).mock.calls[0]).toEqual([files, expect.stringMatching(/^[a-f0-9]{32}$/), {
    customer_no: 'TEST', customer_name_zh: '隔离客户', customer_name_en: 'Synthetic Customer', association_confirmation_required: true,
  }])
})

it('按文件选择类别可恢复不明确名称，变更类别后使用新的受理编号', async () => {
  vi.mocked(api.submitTaskFiles).mockRejectedValue(new Error('synthetic acceptance failure'))
  const { files } = uploadFiles()
  const button = screen.getByRole('button', { name: /上传并识别材料关联/ }) as HTMLButtonElement
  await waitFor(() => expect(button.disabled).toBe(false))
  fireEvent.click(button)
  await waitFor(() => expect(api.submitTaskFiles).toHaveBeenCalledTimes(1))
  await waitFor(() => expect(button.className).not.toContain('ant-btn-loading'))
  fireEvent.click(screen.getByText('文件类别（可选，默认自动识别）'))
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '第1份文件类别' }))
  fireEvent.click(await screen.findByText('商业合同', { selector: '.ant-select-item-option-content' }))
  fireEvent.change(screen.getByLabelText('第1份文件类别依据'), { target: { value: '原件销售合同标题' } })
  fireEvent.click(button)
  await waitFor(() => expect(api.submitTaskFiles).toHaveBeenCalledTimes(2))
  const [initial, revised] = vi.mocked(api.submitTaskFiles).mock.calls
  expect(revised[0]).toEqual(files)
  expect(revised[1]).not.toBe(initial[1])
  expect(revised[2]).toEqual(initial[2])
  expect(revised[3]).toEqual([{ type_code: 'COMMERCIAL_CONTRACT', reason: '原件销售合同标题' }, { type_code: null, reason: '' }])
})
