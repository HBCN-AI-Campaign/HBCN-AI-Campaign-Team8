import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { syntheticRun } from './fixtures/synthetic-review'
import type { TaskAssociationOut } from '@/types'

const { api, http } = vi.hoisted(() => ({
  api: { taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(), executionProgress: vi.fn(), runBusinessReview: vi.fn() },
  http: { get: vi.fn(), put: vi.fn() },
}))
vi.mock('@/api', () => ({ api, http, apiErrorMessage: (_: unknown, fallback: string) => fallback }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (select: (s: unknown) => unknown) => select({ role: 'operator', displayName: '测试经办人' }) }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
import TaskObjectView from '@/views/TaskObjectView'

function deferred<T>() {
  let resolve!: (value: T) => void, reject!: (error: Error) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
function association(code = 'SYNTHETIC', required = true): TaskAssociationOut {
  return { task_code: code, required, status: required ? 'awaiting_confirmation' : 'saved', confirmed: false,
    materials: [{ doc_id: 3, doc_code: 'C1', type_code: 'COMMERCIAL_CONTRACT', label: '合同A', fields: {} }],
    groups: [{ scope_id: 'p1', payment_doc_id: 1, payment_doc_code: 'P1', material_doc_ids: [3], relations: [] }],
    unassigned_document_ids: [] }
}
function detail(code = 'SYNTHETIC', borrower = '当前客户') {
  return { id: 1, task_code: code, borrower, status: 'pending', result_counts: {}, documents: [
    { id: 1, doc_code: 'P1', type_code: 'PAYMENT_INSTRUCTION', fields: {} },
    { id: 3, doc_code: 'C1', type_code: 'COMMERCIAL_CONTRACT', fields: {} },
  ] }
}
function page(code = 'SYNTHETIC') {
  return <ConfigProvider theme={{ token: { motion: false } }}><App><MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <TaskObjectView taskCode={code} />
  </MemoryRouter></App></ConfigProvider>
}
async function openPicker() {
  fireEvent.click(await screen.findByRole('button', { name: '调整材料关联' }))
  return within(screen.getByRole('tree', { name: '案件材料' }).closest('.mt-sidebar') as HTMLElement)
}
async function saveWaiting() {
  const picker = await openPicker()
  fireEvent.click(picker.getByRole('button', { name: '确认关联并开始审核' }))
}

beforeEach(() => {
  vi.clearAllMocks()
  api.taskDetail.mockImplementation(async (code: string) => detail(code))
  api.getResults.mockResolvedValue([])
  api.businessReview.mockImplementation(async (code: string) => ({ ...syntheticRun, task_code: code, findings: [] }))
  http.get.mockImplementation(async (url: string) => ({ data: association(url.includes('CASE-B') ? 'CASE-B' : 'SYNTHETIC') }))
  http.put.mockResolvedValue({ data: { ...association(), status: 'confirmed', confirmed: true } })
})

describe('关联写回执与后读反馈分离', () => {
  it('待确认提示刷新后仍常驻，并从顶部打开原有关联面板，不自动提交审核', async () => {
    const first = render(page())
    expect(await screen.findByText('材料识别已完成，等待确认材料关联后继续审核')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '查看并确认关联' }))
    const picker = within(screen.getByRole('tree', { name: '案件材料' }).closest('.mt-sidebar') as HTMLElement)
    expect(picker.getByRole('button', { name: '确认关联并开始审核' })).toBeTruthy()
    expect(http.put).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    first.unmount()
    render(page())
    expect(await screen.findByText('材料识别已完成，等待确认材料关联后继续审核')).toBeTruthy()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('待确认提示在已确认的任务上不出现', async () => {
    http.get.mockResolvedValue({ data: { ...association(), status: 'confirmed', confirmed: true } })
    render(page())
    await screen.findByText('当前客户')
    await waitFor(() => expect(http.get).toHaveBeenCalled())
    expect(screen.queryByRole('button', { name: '查看并确认关联' })).toBeNull()
  })

  it('确认关联成功后，慢详情不继续占用保存弹窗或重复提交审核', async () => {
    const read = deferred<ReturnType<typeof detail>>()
    render(page())
    await screen.findByText('当前客户')
    api.taskDetail.mockReturnValueOnce(read.promise)
    await saveWaiting()
    await screen.findByText('材料关联已确认，已提交审核。')
    expect(screen.queryByRole('dialog', { name: '材料关联' })).toBeNull()
    expect(http.put).toHaveBeenCalledExactlyOnceWith('/api/tasks/SYNTHETIC/associations', {
      groups: [{ payment_doc_id: 1, material_doc_ids: [3] }], confirm: true, run_review: true,
    })
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    await act(async () => read.resolve(detail()))
  })

  it('成功写入后详情失败说明未刷新，不能改称关联保存失败', async () => {
    render(page())
    await screen.findByText('当前客户')
    api.taskDetail.mockRejectedValueOnce(new Error('detail unavailable'))
    await saveWaiting()
    await screen.findByText('材料关联已确认，已提交审核。')
    await screen.findByText('关联操作已保存，部分状态暂未刷新；请刷新查看，勿重复提交。')
    expect(screen.queryByText('关联保存未完成，请重试。')).toBeNull()
    expect(http.put).toHaveBeenCalledTimes(1)
    expect(screen.getByText('当前客户')).toBeTruthy()
  })

  it('PUT本身失败仍保留当前关联选择和明确失败', async () => {
    render(page())
    http.put.mockRejectedValueOnce(new Error('write rejected'))
    await saveWaiting()
    const picker = within(screen.getByRole('tree', { name: '案件材料' }).closest('.mt-sidebar') as HTMLElement)
    expect(await picker.findByText('关联保存未完成，请重试；当前选择已保留。')).toBeTruthy()
    expect(picker.getByText(/拖到支付指令下移动/)).toBeTruthy()
    expect(screen.queryByText('材料关联已确认，已提交审核。')).toBeNull()
    expect(http.put).toHaveBeenCalledTimes(1)
  })

  it('模式已保存后详情失败仍显示成功，且不启动审核', async () => {
    render(page())
    const toggle = await screen.findByRole('switch', { name: '关联完成后自动继续审核' })
    await waitFor(() => expect(toggle.hasAttribute('disabled')).toBe(false))
    api.taskDetail.mockRejectedValueOnce(new Error('detail unavailable'))
    http.put.mockResolvedValueOnce({ data: association('SYNTHETIC', false) })
    fireEvent.click(toggle)
    await screen.findByText('关联确认方式已保存；本次未启动审核。')
    await screen.findByText('关联操作已保存，部分状态暂未刷新；请刷新查看，勿重复提交。')
    expect(screen.queryByText('关联确认方式保存失败，请重试。')).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('切任务后旧详情及旧刷新失败不进入当前任务', async () => {
    const read = deferred<ReturnType<typeof detail>>()
    const view = render(page())
    await screen.findByText('当前客户')
    api.taskDetail.mockReturnValueOnce(read.promise)
    await saveWaiting()
    await screen.findByText('材料关联已确认，已提交审核。')
    view.rerender(page('CASE-B'))
    await waitFor(() => expect(api.taskDetail).toHaveBeenCalledWith('CASE-B'))
    await act(async () => read.resolve(detail('SYNTHETIC', '旧任务客户')))
    expect(screen.queryByText('旧任务客户')).toBeNull()
    expect(screen.queryByText('关联操作已保存，部分状态暂未刷新；请刷新查看，勿重复提交。')).toBeNull()
  })

  it('同任务晚到的第一次详情不覆盖第二次保存后详情，结果读取仍能落地', async () => {
    const oldRead = deferred<ReturnType<typeof detail>>()
    render(page())
    await screen.findByText('当前客户')
    api.taskDetail.mockReturnValueOnce(oldRead.promise)
    await saveWaiting()
    await screen.findByText('材料关联已确认，已提交审核。')
    const toggle = screen.getByRole('switch', { name: '关联完成后自动继续审核' })
    await waitFor(() => expect(toggle.hasAttribute('disabled')).toBe(false))
    http.put.mockResolvedValueOnce({ data: association('SYNTHETIC', false) })
    api.taskDetail.mockResolvedValueOnce(detail('SYNTHETIC', '后续保存客户'))
    fireEvent.click(toggle)
    await screen.findByText('后续保存客户')
    await act(async () => oldRead.resolve(detail('SYNTHETIC', '迟到旧客户')))
    expect(screen.queryByText('迟到旧客户')).toBeNull()
    expect(screen.getByText('后续保存客户')).toBeTruthy()
    expect(api.getResults).toHaveBeenCalledTimes(1)
  })

  it('背景详情应用后才刷新结果，实际新结果可落到页面', async () => {
    const read = deferred<ReturnType<typeof detail>>()
    const results = deferred<unknown[]>()
    render(page())
    await screen.findByText('当前客户')
    api.taskDetail.mockReturnValueOnce(read.promise)
    api.getResults.mockReturnValueOnce(results.promise)
    await saveWaiting()
    await screen.findByText('材料关联已确认，已提交审核。')
    expect(api.getResults).toHaveBeenCalledTimes(1)
    await act(async () => read.resolve(detail()))
    await waitFor(() => expect(api.getResults).toHaveBeenCalledTimes(2))
    await act(async () => results.resolve([{ rule_id: 'SYNC', rule_name: '关联刷新后的检查', rule_no: 1,
      sub_no: 1, dimension: 'A', status: 'pass', why: '本次实际读取', suggestion: '', detail: [] }]))
    fireEvent.click(screen.getByRole('button', { name: /深度思考/ }))
    expect(await screen.findByText('关联刷新后的检查')).toBeTruthy()
  })
})
