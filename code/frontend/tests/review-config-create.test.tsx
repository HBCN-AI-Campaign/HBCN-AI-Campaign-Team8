import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import CreateTaskView from '@/views/CreateTaskView'
import { api } from '@/api'
import { reviewConfigApi } from '@/review-config/api'

const { navigate } = vi.hoisted(() => ({ navigate: vi.fn() }))
vi.mock('react-router-dom', async original => ({ ...await original<object>(), useNavigate: () => navigate }))
vi.mock('@/api', async original => ({ ...await original<object>(), api: {
  submitTaskFiles: vi.fn(), resumeParseRun: vi.fn(), searchCustomers: vi.fn().mockResolvedValue([]),
} }))
vi.mock('@/review-config/api', () => ({ reviewConfigApi: { ruleSets: vi.fn() } }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))

it('uploads the selected business and independent switches through the real creation form', async () => {
  vi.mocked(reviewConfigApi.ruleSets).mockResolvedValue({ can_edit: true, items: [
    { id: 'guarantee_personal', name: '个人担保', business_stage: 'pre_loan', enabled: true, version: 1, definition: {} },
  ] })
  vi.mocked(api.submitTaskFiles).mockResolvedValue({ run_id: 'a'.repeat(32), state: 'queued', task_code: 'TEST-1' })
  const { container } = render(<App><CreateTaskView /></App>)
  fireEvent.change(screen.getByLabelText('本次客户号'), { target: { value: 'synthetic-1' } })
  fireEvent.change(screen.getByLabelText('本次客户中文名称'), { target: { value: '隔离测试' } })
  fireEvent.change(screen.getByLabelText('本次客户英文名称'), { target: { value: 'Synthetic Only' } })
  const selector = screen.getByRole('combobox', { name: '审核业务类别' })
  await waitFor(() => expect(selector.hasAttribute('disabled')).toBe(false))
  fireEvent.mouseDown(selector)
  fireEvent.click(await screen.findByText('个人担保', { selector: '.ant-select-item-option-content' }))
  fireEvent.click(screen.getByText('审核设置'))
  fireEvent.click(screen.getByRole('switch', { name: '允许助手填写' }))
  const file = new File(['synthetic only'], 'guarantee.pdf', { type: 'application/pdf' })
  fireEvent.change(container.querySelector('input[type="file"]')!, { target: { files: [file] } })
  const upload = screen.getByRole('button', { name: /上传并识别材料关联/ })
  await waitFor(() => expect(upload.hasAttribute('disabled')).toBe(false))
  fireEvent.click(upload)
  await waitFor(() => expect(api.submitTaskFiles).toHaveBeenCalledWith([file], expect.stringMatching(/^[a-f0-9]{32}$/),
    expect.objectContaining({ rule_set_id: 'guarantee_personal', assistant_fill_enabled: true, privacy_enabled: false })))
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/tasks/TEST-1'))
})


afterEach(() => { cleanup(); window.history.replaceState({}, '', '/') })

it('D1 selects an enabled guarantee rule set from the guarantee filter', async () => {
  window.history.replaceState({}, '', '/create?business=guarantee')
  vi.mocked(reviewConfigApi.ruleSets).mockResolvedValue({ can_edit: true, items: [
    { id: 'disbursement', name: '贷款', business_stage: 'pre_loan', enabled: true, version: 1, definition: {} },
    { id: 'guarantee_corporate', name: '公司担保', business_stage: 'pre_loan', enabled: false, version: 1, definition: {} },
    { id: 'guarantee_personal', name: '个人担保', business_stage: 'pre_loan', enabled: true, version: 1, definition: {} },
  ] })
  render(<App><CreateTaskView /></App>)
  expect(await screen.findByText('个人担保')).toBeTruthy()
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '审核业务类别' }))
  expect(screen.queryByText('贷款', { selector: '.ant-select-item-option-content' })).toBeNull()
})

it('D1 restores the run rule snapshot before a stale guarantee filter', async () => {
  const run = 'c'.repeat(32)
  window.history.replaceState({}, '', `/create?business=guarantee&run=${run}`)
  vi.mocked(reviewConfigApi.ruleSets).mockResolvedValue({ can_edit: true, items: [
    { id: 'disbursement', name: '贷款', business_stage: 'pre_loan', enabled: true, version: 1, definition: {} },
    { id: 'guarantee_personal', name: '个人担保', business_stage: 'pre_loan', enabled: true, version: 1, definition: {} },
  ] })
  vi.mocked(api.resumeParseRun).mockResolvedValue({ suggested_task_code: 'synthetic', suggested_borrower: '', suggested_currency: '', suggested_amount: null,
    parse_run_id: run, review_config: { rule_set_id: 'disbursement' }, documents: [
      { doc_code: 'X', type_code: 'FOL', type_label: '授信函', source_filename: 'synthetic.pdf', fields: [] },
    ] })
  render(<App><CreateTaskView /></App>)
  expect(await screen.findByText('提款币种')).toBeTruthy()
  expect(await screen.findByText('贷款')).toBeTruthy()
})

it('D1 does not silently choose loan when the historical run lacks a rule snapshot', async () => {
  const run = 'd'.repeat(32)
  window.history.replaceState({}, '', `/create?run=${run}`)
  vi.mocked(reviewConfigApi.ruleSets).mockResolvedValue({ can_edit: true, items: [
    { id: 'disbursement', name: '贷款', business_stage: 'pre_loan', enabled: true, version: 1, definition: {} },
  ] })
  vi.mocked(api.resumeParseRun).mockResolvedValue({ suggested_task_code: 'synthetic', suggested_borrower: '', suggested_currency: '', suggested_amount: null,
    parse_run_id: run, documents: [{ doc_code: 'X', type_code: 'FOL', type_label: '授信函', source_filename: 'synthetic.pdf', fields: [] }] })
  render(<App><CreateTaskView /></App>)
  expect(await screen.findByText('原解析记录未保存业务类别，请选择本次业务后继续。')).toBeTruthy()
  expect(screen.getByRole('combobox', { name: '审核业务类别' }).hasAttribute('disabled')).toBe(false)
})
