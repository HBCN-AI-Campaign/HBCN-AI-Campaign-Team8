import { act, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MessageInstance } from 'antd/es/message/interface'
import type { TaskDetail } from '@/types'
import { syntheticRun } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  executionProgress: vi.fn(), parseFiles: vi.fn(), supplementTask: vi.fn(),
  verifyDocumentFields: vi.fn(), updateDocFields: vi.fn(), runBusinessReview: vi.fn() }))
const http = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/api', () => ({ api, http,
  apiErrorMessage: (_: unknown, fallback: string) => fallback }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (select: (s: unknown) => unknown) =>
  select({ role: 'operator', displayName: '隔离经办人' }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/PaymentReviewSummary', () => ({ default: () => null }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({
  useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }),
}))
import TaskObjectView from '@/views/TaskObjectView'
import { useChecks } from '@/views/task-object/hooks/useChecks'

function deferred<T>() {
  let resolve!: (v: T) => void
  return { promise: new Promise<T>(yes => { resolve = yes }), resolve: (v: T) => resolve(v) }
}
function detail(value = '100', incoming = false): TaskDetail {
  return { id: 1, task_code: 'SYNTHETIC', borrower: '隔离客户', status: 'pending', result_counts: {},
    documents: [{ id: 51, doc_code: 'FOL1', type_code: 'FACILITY_LETTER', fields: {
      amount: value, _parsing: { fields: { amount: { machine: {
        key: 'amount', label: '额度', kind: 'number', value: '100', confidence: 0,
      } } } },
    }, field_decisions: { amount: { working_value: value, value_origin: 'human', verification_status: 'needs_review' } } },
    ...(incoming ? [{ id: 52, doc_code: 'WAYBILL-S01', type_code: 'WAYBILL', fields: {} }] : [])],
  } as TaskDetail
}
function page() {
  return <ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/tasks/SYNTHETIC?tab=parsing-evidence']}
      future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><TaskObjectView taskCode="SYNTHETIC" /></MemoryRouter>
  </App></ConfigProvider>
}
async function openMaterialModal() {
  fireEvent.click(await screen.findByRole('button', { name: /管理材料与关联/ }))
  fireEvent.click(await screen.findByRole('tab', { name: '材料文件' }))
  fireEvent.click(await screen.findByRole('button', { name: '新增材料', exact: true }))
}
async function submitMaterial() {
  await openMaterialModal()
  const dialog = await screen.findByRole('dialog', { name: '新增材料或补充说明' })
  fireEvent.change(dialog.querySelector('input[type="file"]')!, { target: {
    files: [new File(['isolated receipt fixture'], '新增运单.pdf', { type: 'application/pdf' })],
  } })
  await within(dialog).findByText('识别完成，共 1 份补件单据，尚未保存', {}, { timeout: 10000 })
  fireEvent.change(within(dialog).getByPlaceholderText('补件说明（可空；可记录本次补充或更正内容）'), {
    target: { value: '本次新增运单，保留未确认说明' },
  })
  const save = within(dialog).getByRole('button', { name: /保存材料与说明/ }) as HTMLButtonElement
  await waitFor(() => expect(save.disabled).toBe(false))
  fireEvent.click(save)
  await waitFor(() => expect(api.taskDetail).toHaveBeenCalledTimes(2))
  return dialog
}
async function saveCurrentField() {
  fireEvent.click(await screen.findByRole('button', { name: '额度 展开' }))
  const editor = screen.getByLabelText('额度 当前值') as HTMLTextAreaElement
  expect(editor.disabled).toBe(false)
  fireEvent.change(editor, { target: { value: '200' } })
  fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
  await waitFor(() => expect(api.verifyDocumentFields).toHaveBeenCalledOnce())
  await waitFor(() => expect(screen.queryByText('待保存')).toBeNull())
  expect((screen.getByLabelText('额度 当前值') as HTMLTextAreaElement).value).toBe('200')
}
beforeEach(() => {
  vi.clearAllMocks()
  http.get.mockResolvedValue({ data: { task_code: 'SYNTHETIC', required: false, confirmed: true,
    status: 'saved', groups: [], materials: [], events: [], unassigned_document_ids: [] } })
  api.taskDetail.mockResolvedValue(detail())
  api.getResults.mockResolvedValue([])
  api.businessReview.mockResolvedValue({ ...syntheticRun, findings: [], current_supplement_digest: 'before' })
  api.executionProgress.mockResolvedValue(null)
  api.parseFiles.mockResolvedValue({ suggested_task_code: '', suggested_borrower: '', suggested_currency: '',
    suggested_amount: null, parse_run_id: 'isolated-receipt', documents: [{ doc_code: 'WAYBILL-01',
      type_code: 'WAYBILL', type_label: '运单', source_filename: '新增运单.pdf', pdf_file: 'uploads/isolated/new.pdf', fields: [] }] })
  api.supplementTask.mockResolvedValue({ task_code: 'SYNTHETIC', status: 'pending', needs_recheck: true })
  api.updateDocFields.mockResolvedValue(detail('200', true))
  api.verifyDocumentFields.mockResolvedValue(detail('200', true))
})

describe('补件后读服从后续字段写回执（真实页面装配，隔离API）', () => {
  it('补件只增加材料而run和关联状态不变时，重新读取分组并展示新增支付指令', async () => {
    const old = deferred<TaskDetail>()
    const initial = { task_code: 'SYNTHETIC', required: true, confirmed: true, status: 'confirmed',
      groups: [], materials: [], events: [], unassigned_document_ids: [] }
    let incoming = false
    http.get.mockImplementation(async () => ({ data: incoming ? { ...initial, groups: [
      { scope_id: 'payment:PAYMENT_INSTRUCTION-S01', payment_doc_id: 52,
        payment_doc_code: 'PAYMENT_INSTRUCTION-S01', material_doc_ids: [], relations: [] },
    ] } : initial }))
    render(page())
    await screen.findByText('隔离客户')
    await waitFor(() => expect(http.get).toHaveBeenCalled())
    const readsBefore = http.get.mock.calls.length
    api.taskDetail.mockReturnValueOnce(old.promise)
    await submitMaterial()
    incoming = true
    const fresh = detail('100', true)
    fresh.documents[1] = { ...fresh.documents[1], doc_code: 'PAYMENT_INSTRUCTION-S01', type_code: 'PAYMENT_INSTRUCTION' }
    await act(async () => old.resolve(fresh))
    await waitFor(() => expect(http.get.mock.calls.length).toBeGreaterThan(readsBefore))
    fireEvent.click(screen.getByRole('button', { name: /管理材料与关联/ }))
    expect(await screen.findByText('支付指令 · PAYMENT_INSTRUCTION-S01')).toBeTruthy()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect(api.parseFiles).toHaveBeenCalledOnce()
    expect(api.supplementTask).toHaveBeenCalledOnce()
  }, 180000)

  it('成功补件关闭模态后可正常更正字段，旧详情晚到不回退200', async () => {
    const old = deferred<TaskDetail>()
    render(page())
    await screen.findByText('隔离客户')
    api.taskDetail.mockReturnValueOnce(old.promise)
    await submitMaterial()
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '新增材料或补充说明' })).toBeNull())
    await saveCurrentField()
    await act(async () => old.resolve(detail('100', true)))
    expect((screen.getByLabelText('额度 当前值') as HTMLTextAreaElement).value).toBe('200')
    expect(api.supplementTask).toHaveBeenCalledOnce()
    expect(api.updateDocFields).toHaveBeenCalledOnce()
    expect(api.parseFiles).toHaveBeenCalledOnce()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  }, 180000)

  it('补件响应未确认时正常关闭模态再更正字段，旧恢复不回退且保留补件说明', async () => {
    const old = deferred<TaskDetail>()
    render(page())
    await screen.findByText('隔离客户')
    api.supplementTask.mockRejectedValueOnce(new Error('isolated lost response'))
    api.taskDetail.mockReturnValueOnce(old.promise)
    const dialog = await submitMaterial()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Close', exact: true }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '新增材料或补充说明' })).toBeNull())
    await saveCurrentField()
    await act(async () => old.resolve(detail()))
    expect((screen.getByLabelText('额度 当前值') as HTMLTextAreaElement).value).toBe('200')
    await openMaterialModal()
    const reopened = await screen.findByRole('dialog', { name: '新增材料或补充说明' })
    expect(within(reopened).getByDisplayValue('本次新增运单，保留未确认说明')).toBeTruthy()
    expect(screen.queryByText('材料已保存，原审核结果待更新；可在审核页发起重审')).toBeNull()
    expect(api.supplementTask).toHaveBeenCalledOnce()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  }, 180000)

  it('没有交叉写时自身TaskOut合入不阻挡补件新详情正常显示', async () => {
    const old = deferred<TaskDetail>()
    render(page())
    await screen.findByText('隔离客户')
    api.taskDetail.mockReturnValueOnce(old.promise)
    await submitMaterial()
    await act(async () => old.resolve(detail('150', true)))
    fireEvent.click(await screen.findByRole('button', { name: '额度 展开' }))
    expect((screen.getByLabelText('额度 当前值') as HTMLTextAreaElement).value).toBe('150')
    expect(screen.getByText('2 份材料')).toBeTruthy()
    expect(api.updateDocFields).not.toHaveBeenCalled()
    expect(api.supplementTask).toHaveBeenCalledOnce()
  }, 180000)
})

describe('补件读回应用器复用现有详情代次', () => {
  it('捕获后启动load会拒旧读且不清新loading，新详情和结果仍能落地', async () => {
    const fresh = deferred<TaskDetail>(), rows = deferred<never[]>()
    const { result } = renderHook(() => useChecks('SYNTHETIC', {} as MessageInstance))
    act(() => result.current.setDetail(detail()))
    const checks = result.current as ReturnType<typeof useChecks> & { captureDetailRefresh?: () => (d: TaskDetail) => boolean }
    expect(typeof checks.captureDetailRefresh).toBe('function')
    const apply = checks.captureDetailRefresh!()
    api.taskDetail.mockReturnValueOnce(fresh.promise)
    api.getResults.mockReturnValueOnce(rows.promise)
    let pending!: Promise<unknown>
    act(() => { pending = result.current.load() })
    expect(result.current.loading).toBe(true)
    let accepted = true
    act(() => { accepted = apply(detail('999')) })
    expect(accepted).toBe(false)
    expect(result.current.loading).toBe(true)
    await act(async () => { fresh.resolve(detail('200')); rows.resolve([]); await pending })
    expect(result.current.detail?.documents[0].fields.amount).toBe('200')
    expect(result.current.loading).toBe(false)
    expect(result.current.loadError).toBe(false)
  })

})
