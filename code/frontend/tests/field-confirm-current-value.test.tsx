import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { DocumentOut } from '@/types'
import { syntheticRun } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  executionProgress: vi.fn(), verifyDocumentFields: vi.fn(), updateDocFields: vi.fn(), runBusinessReview: vi.fn() }))
vi.mock('@/api', () => ({ api, http: { get: async () => ({ data: { groups: [], events: [] } }) },
  apiErrorMessage: (_error: unknown, fallback: string) => fallback }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: { role: string; displayName: string }) => unknown) =>
  selector({ role: 'operator', displayName: '隔离测试经办人' }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', async importOriginal => ({
  ...await importOriginal<typeof import('@/views/task-object/MaterialSidebar')>(), default: () => null,
}))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({
  useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }),
}))
vi.mock('@/views/task-object/taskMailApi', () => ({ taskMailApi: { get: async () => ({
  versions: [], current: null, current_review: { is_current: false }, can_edit: false,
}) } }))
import TaskObjectView from '@/views/TaskObjectView'

const source = { page: 1, bbox: [.1, .2, .8, .3] }
function documentFor(value: unknown, workingValue: unknown, status: string): DocumentOut {
  return { id: 51, doc_code: 'SYNTHETIC-FOL', type_code: 'FACILITY_LETTER',
    fields: { amount: value, _parsing: { source_sha256: 'synthetic-only', fields: { amount: {
      machine: { key: 'amount', label: '额度', kind: 'number', value, confidence: 0, source },
    } } } }, field_sources: { amount: source },
    field_decisions: { amount: { value, working_value: workingValue, effective_value: workingValue,
      verification_status: status, value_origin: 'human', source } } }
}
function mount(document: DocumentOut) {
  const detail = { id: 1, task_code: 'SYNTHETIC', status: 'to_recheck', borrower: '隔离客户',
    documents: [document], result_counts: {} }
  api.taskDetail.mockResolvedValue(detail); api.verifyDocumentFields.mockResolvedValue(detail)
  render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/tasks/SYNTHETIC?tab=parsing-evidence']}
      future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <TaskObjectView taskCode="SYNTHETIC" />
    </MemoryRouter>
  </App></ConfigProvider>)
}
async function confirm() {
  fireEvent.click(await screen.findByRole('button', { name: '额度 展开' }))
  fireEvent.click(screen.getByRole('button', { name: /^确\s*认$/ }))
}
beforeEach(() => {
  vi.clearAllMocks()
  api.getResults.mockResolvedValue([])
  api.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'SYNTHETIC', findings: [] })
  api.executionProgress.mockResolvedValue(null)
})

describe('确认当前展示值而非保留旧值（隔离API）', () => {
  it('没有当前定位仍可人工确认，等待核实回执时有忙碌且不重复提交', async () => {
    const document = documentFor('100', '100', 'needs_review')
    document.field_sources = {}
    document.field_decisions!.amount.source = null
    let finish!: (detail: unknown) => void
    mount(document)
    api.verifyDocumentFields.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    await confirm()
    await waitFor(() => expect(api.verifyDocumentFields).toHaveBeenCalledExactlyOnceWith('SYNTHETIC', 51, [{
      field_key: 'amount', status: 'confirmed', basis_note: '人工核实当前工作值', source_ref: '',
    }]))
    const button = window.document.querySelector<HTMLButtonElement>('.field-row-actions .ant-btn-primary')!
    expect(button.classList.contains('ant-btn-loading')).toBe(true)
    fireEvent.click(button)
    expect(api.verifyDocumentFields).toHaveBeenCalledOnce()
    finish({ id: 1, task_code: 'SYNTHETIC', status: 'to_recheck', documents: [document], result_counts: {} })
    await waitFor(() => expect(button.classList.contains('ant-btn-loading')).toBe(false))
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
  it('改值后不等慢结果读取才确认，也不把旧machine位置当新值出处', async () => {
    const original = documentFor('100', '100', 'needs_review')
    const updated = documentFor('200', '200', 'needs_review')
    updated.field_sources = {}
    updated.fields._field_edits = [{ field_key: 'amount', old_value: '100', value: '200' }]
    // 后端decision仍可能携带旧machine.source，不能引用它核实新值。
    const detail = { id: 1, task_code: 'SYNTHETIC', status: 'to_recheck', documents: [updated], result_counts: {} }
    mount(original)
    fireEvent.click(await screen.findByRole('button', { name: '额度 展开' }))
    await waitFor(() => expect(api.businessReview).toHaveBeenCalled())
    api.getResults.mockImplementation(() => new Promise(() => {}))
    api.businessReview.mockImplementation(() => new Promise(() => {}))
    api.updateDocFields.mockResolvedValue(detail)
    api.verifyDocumentFields.mockResolvedValue(detail)
    fireEvent.change(screen.getByLabelText('额度 当前值'), { target: { value: '200' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    await waitFor(() => expect(api.verifyDocumentFields).toHaveBeenCalledExactlyOnceWith('SYNTHETIC', 51, [{
      field_key: 'amount', status: 'confirmed', basis_note: '人工核实当前工作值', source_ref: '',
    }]))
    await waitFor(() => expect(document.querySelectorAll('.ant-btn-loading')).toHaveLength(0))
    expect(screen.queryByText('待保存')).toBeNull()
    expect(api.updateDocFields).toHaveBeenCalledOnce()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
  it('字段写入未确认时先给反馈并保留草稿，不等待快照恢复', async () => {
    mount(documentFor('100', '100', 'needs_review'))
    fireEvent.click(await screen.findByRole('button', { name: '额度 展开' }))
    await waitFor(() => expect(api.businessReview).toHaveBeenCalled())
    api.updateDocFields.mockRejectedValue(new Error('synthetic connection lost'))
    api.taskDetail.mockImplementation(() => new Promise(() => {}))
    api.getResults.mockImplementation(() => new Promise(() => {}))
    api.businessReview.mockImplementation(() => new Promise(() => {}))
    fireEvent.change(screen.getByLabelText('额度 当前值'), { target: { value: '200' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    expect(await screen.findByText(/字段保存响应未确认/)).toBeTruthy()
    expect(screen.getByText('待保存')).toBeTruthy()
    expect(api.verifyDocumentFields).not.toHaveBeenCalled()
  })
  it('值已保存但核实失败时只显示一次准确的失败提示', async () => {
    const original = documentFor('100', '100', 'needs_review')
    const updated = documentFor('200', '200', 'needs_review')
    const detail = { id: 1, task_code: 'SYNTHETIC', status: 'to_recheck', documents: [updated], result_counts: {} }
    mount(original)
    fireEvent.click(await screen.findByRole('button', { name: '额度 展开' }))
    api.updateDocFields.mockResolvedValue(detail)
    api.verifyDocumentFields.mockRejectedValue(new Error('synthetic confirmation failed'))
    fireEvent.change(screen.getByLabelText('额度 当前值'), { target: { value: '200' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    expect(await screen.findByText('新值已保存，人工核实未完成；请核对后再操作。')).toBeTruthy()
    expect(screen.queryByText(/字段核实响应未确认/)).toBeNull()
    await waitFor(() => expect(screen.queryByText('待保存')).toBeNull())
    expect((screen.getByLabelText('额度 当前值') as HTMLTextAreaElement).value).toBe('200')
    expect(api.updateDocFields).toHaveBeenCalledOnce()
    expect(api.verifyDocumentFields).toHaveBeenCalledOnce()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
  it('旧恢复读取晚于下一次成功保存返回时不覆盖新值', async () => {
    const original = documentFor('100', '100', 'needs_review')
    const updated = documentFor('300', '300', 'needs_review')
    const oldDetail = { id: 1, task_code: 'SYNTHETIC', status: 'to_recheck', documents: [original], result_counts: {} }
    const newDetail = { ...oldDetail, documents: [updated] }
    mount(original)
    fireEvent.click(await screen.findByRole('button', { name: '额度 展开' }))
    let recover!: (detail: unknown) => void
    api.taskDetail.mockImplementation(() => new Promise(resolve => { recover = resolve }))
    api.updateDocFields.mockRejectedValueOnce(new Error('synthetic first write lost')).mockResolvedValue(newDetail)
    api.verifyDocumentFields.mockResolvedValue(newDetail)
    fireEvent.change(screen.getByLabelText('额度 当前值'), { target: { value: '200' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    expect(await screen.findByText(/字段保存响应未确认/)).toBeTruthy()
    await waitFor(() => expect(window.document.querySelector('.field-row-actions .ant-btn-loading')).toBeNull())
    fireEvent.change(screen.getByLabelText('额度 当前值'), { target: { value: '300' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    await waitFor(() => expect(api.verifyDocumentFields).toHaveBeenCalledOnce())
    await waitFor(() => expect(screen.queryByText('待保存')).toBeNull())
    await act(async () => { recover(oldDetail) })
    expect((screen.getByLabelText('额度 当前值') as HTMLTextAreaElement).value).toBe('300')
    expect(api.updateDocFields).toHaveBeenCalledTimes(2)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
  it.each(['absent_in_source', 'masked_in_source'])('%s空采用值不会重新确认旧金额', async status => {
    const document = documentFor('100', null, status)
    mount(document)
    await confirm()
    expect(await screen.findByText(/当前尚无已保存的工作值/)).toBeTruthy()
    expect((screen.getByLabelText('额度 当前值') as HTMLTextAreaElement).value).toBe('')
    expect(api.verifyDocumentFields).not.toHaveBeenCalled()
    expect(api.updateDocFields).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect(document.fields.amount).toBe('100')
    expect(document.field_decisions!.amount.verification_status).toBe(status)
  })
  it.each(['100', 0])('正常非空采用值%s仍走原确认接口', async value => {
    mount(documentFor(value, value, 'needs_review'))
    await confirm()
    await waitFor(() => expect(api.verifyDocumentFields).toHaveBeenCalledExactlyOnceWith('SYNTHETIC', 51, [{
      field_key: 'amount', status: 'confirmed', basis_note: '已在原件证据中核对',
      source_ref: '第1页 0.1,0.2,0.8,0.3',
    }]))
    expect(api.updateDocFields).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
  it('保存同一旧金额后仍尊重服务器保留的空采用值', async () => {
    const document = documentFor('100', null, 'absent_in_source')
    const detail = { id: 1, task_code: 'SYNTHETIC', status: 'to_recheck',
      documents: [document], result_counts: {} }
    api.updateDocFields.mockResolvedValue(detail)
    mount(document)
    fireEvent.click(await screen.findByRole('button', { name: '额度 展开' }))
    fireEvent.change(screen.getByLabelText('额度 当前值'), { target: { value: '100' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    expect(await screen.findByText(/当前尚无已保存的工作值/)).toBeTruthy()
    expect(api.updateDocFields).toHaveBeenCalledExactlyOnceWith('SYNTHETIC', 51,
      [{ field_key: 'amount', value: '100' }])
    expect(api.verifyDocumentFields).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
})
