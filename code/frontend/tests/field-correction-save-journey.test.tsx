import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { CheckResult, DocumentOut, TaskDetail } from '@/types'
import { syntheticRun } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  updateDocFields: vi.fn(), verifyDocumentFields: vi.fn(), runBusinessReview: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(), api,
  http: { get: async () => ({ data: { task_code: 'FL12', required: false, confirmed: true,
    groups: [], materials: [], events: [] } }) },
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: Object.assign(
  (select: (state: { role: string }) => unknown) => select({ role: 'operator' }),
  { getState: () => ({ role: 'operator', token: 'isolated-token' }) },
) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ terms: [], matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
// Keep actual TaskView, useChecks/useBusinessReview, legacy rule Table and its
// edit icon, both real controlled AntD Modals, TextArea, footer and cancel/X.
// No mocked modal shell or direct saveEdit/onOk callback is used.
import TaskObjectView from '@/views/TaskObjectView'

const field = 'FL12_AMOUNT'
const fieldLabel = '更正保存金额'
const rowLabel = '本轮规则比较金额'
const dialogName = `更正字段：${rowLabel}`
const pdf = 'uploads/isolated/fl12-current.pdf'
function material(value = '100'): DocumentOut {
  const machine = { key: field, label: fieldLabel, value: '100', kind: 'text', confidence: 1 }
  return { id: 121, doc_code: 'FACILITY_LETTER-01', type_code: 'FACILITY_LETTER', pdf_file: pdf,
    fields: { [field]: value, _parsing: { fields: { [field]: { machine } } } },
    field_sources: {}, field_decisions: { [field]: { working_value: value, verification_status: 'needs_review' } } }
}
function detail(value = '100'): TaskDetail {
  return { id: 121, task_code: 'FL12', borrower: '字段保存旅程隔离客户', submitted_by: 1,
    status: 'pending', documents: [material(value)], result_counts: {} } as TaskDetail
}
const rule: CheckResult = { rule_id: 'FL12-comparison', rule_name: '字段更正保存比较', rule_no: 1, sub_no: 1,
  rule_no_name: '字段更正保存比较', dimension: 'A', status: 'pass', why: '隔离的旧规则比较值', suggestion: '',
  detail: [[rowLabel, '100', '', { doc_id: 121, doc_code: 'FACILITY_LETTER-01', field_key: field,
    pdf_file: pdf, page: 1, bbox: [0.1, 0.1, 0.3, 0.3] }]] }

let savedDetail: TaskDetail
let reviewCurrent: boolean
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (error: unknown) => void
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
function mount() {
  return render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/tasks/FL12?tab=parsing-evidence']}
      future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><TaskObjectView taskCode="FL12" /></MemoryRouter>
  </App></ConfigProvider>)
}
async function ready() {
  await screen.findByRole('button', { name: `${fieldLabel} 展开` }, { timeout: 10000 })
  await waitFor(() => expect(document.querySelector('[aria-busy="true"]')).toBeNull(), { timeout: 10000 })
}
async function openRuleDetails() {
  fireEvent.click(screen.getByRole('tab', { name: /智能审核/ }))
  fireEvent.click(await screen.findByRole('button', { name: '深度思考', exact: true }))
  const dialog = await screen.findByRole('dialog', { name: '审核明细' }, { timeout: 10000 })
  await ensureRuleRow(dialog)
  return dialog
}
async function ensureRuleRow(detailsDialog: HTMLElement) {
  // A changed review snapshot remounts the real Collapse in its default closed
  // state. Expand only a closed header; never toggle an already visible group.
  const group = await within(detailsDialog).findByText('字段更正保存比较')
  const header = group.closest<HTMLElement>('[role="button"]')!
  expect(header).not.toBeNull()
  if (header.getAttribute('aria-expanded') === 'false') fireEvent.click(header)
  const label = await within(detailsDialog).findByText(rowLabel)
  return label.closest('tr')!
}
async function openCorrection(detailsDialog: HTMLElement) {
  const row = await ensureRuleRow(detailsDialog)
  const editButton = row.querySelector<HTMLButtonElement>('button.rule-edit-btn')
  expect(editButton).not.toBeNull()
  fireEvent.click(editButton!)
  // rc-util/useId returns the literal test-id in NODE_ENV=test, so two actual
  // rc-dialog Modals share aria-labelledby. Find the unique real title instead
  // of resolving the second dialog's accessible name through the first ID.
  const title = await screen.findByText(dialogName, { selector: '.ant-modal-title' }, { timeout: 10000 })
  const dialog = title.closest<HTMLElement>('[role="dialog"]')!
  expect(dialog).not.toBeNull()
  const input = within(dialog).getByPlaceholderText('请输入正确的值') as HTMLTextAreaElement
  expect(input.value).toBe('100') // The table deliberately keeps the old review value.
  return { dialog, input }
}
async function closed(dialog: HTMLElement) {
  const wrapper = dialog.closest<HTMLElement>('.ant-modal-wrap')!
  await waitFor(() => expect(dialog.isConnected && getComputedStyle(wrapper).display !== 'none').toBe(false),
    { timeout: 10000 })
}
async function readSavedField(detailsDialog: HTMLElement, value: string) {
  fireEvent.click(within(detailsDialog).getByRole('button', { name: 'Close', exact: true }))
  await closed(detailsDialog)
  fireEvent.click(screen.getByRole('tab', { name: /识别与证据/ }))
  fireEvent.click(await screen.findByRole('button', { name: `${fieldLabel} 展开` }))
  expect((screen.getByRole('textbox', { name: `${fieldLabel} 当前值` }) as HTMLInputElement).value).toBe(value)
}

beforeEach(() => {
  vi.resetAllMocks()
  savedDetail = detail()
  reviewCurrent = true
  api.taskDetail.mockImplementation(async () => structuredClone(savedDetail))
  api.getResults.mockImplementation(async () => [structuredClone(rule)])
  api.businessReview.mockImplementation(async () => ({ ...syntheticRun, task_code: 'FL12',
    is_current: reviewCurrent, findings: [] }))
})

describe('旧规则比较表的真实字段更正保存旅程（离线API）', () => {
  it('正常取消无写；200保存等待锁住编辑与关闭，实际200回执后保留旧审核并显式重审', async () => {
    mount()
    await ready()
    const detailsDialog = await openRuleDetails()
    const cancelled = await openCorrection(detailsDialog)
    fireEvent.change(cancelled.input, { target: { value: '200' } })
    fireEvent.click(within(cancelled.dialog).getByRole('button', { name: /^取\s*消$/ }))
    await closed(cancelled.dialog)
    expect(api.updateDocFields).not.toHaveBeenCalled()

    const { dialog, input } = await openCorrection(detailsDialog)
    fireEvent.change(input, { target: { value: '200' } })
    const pending = deferred<TaskDetail>()
    api.updateDocFields.mockReturnValueOnce(pending.promise)
    const resultsBefore = api.getResults.mock.calls.length
    const reviewBefore = api.businessReview.mock.calls.length
    fireEvent.click(within(dialog).getByRole('button', { name: '保存修改', exact: true }))
    await waitFor(() => expect(api.updateDocFields).toHaveBeenCalledExactlyOnceWith('FL12', 121,
      [{ field_key: field, value: '200' }]))

    const acceptsLaterDraft = !input.readOnly && !input.disabled
    // Soft checks deliberately let the valid before finish the actual loss chain.
    // The after never sends synthetic change events to native readOnly/disabled inputs.
    expect.soft(acceptsLaterDraft, 'pending PATCH200 must not offer a new editable draft').toBe(false)
    const cancel = within(dialog).getByRole('button', { name: /^取\s*消$/ }) as HTMLButtonElement
    const close = within(dialog).queryByRole('button', { name: 'Close', exact: true }) as HTMLButtonElement | null
    expect.soft(cancel.disabled, 'pending save cannot cancel its editor').toBe(true)
    expect.soft(!close || close.disabled, 'pending save cannot close its editor with X').toBe(true)
    if (acceptsLaterDraft) {
      fireEvent.change(input, { target: { value: '300' } })
      expect(input.value).toBe('300')
      expect(api.updateDocFields).toHaveBeenCalledExactlyOnceWith('FL12', 121, [{ field_key: field, value: '200' }])
    } else {
      fireEvent.click(cancel)
      if (close) fireEvent.click(close)
      fireEvent.keyDown(dialog, { key: 'Escape', keyCode: 27, which: 27 })
      const wrapper = dialog.closest<HTMLElement>('.ant-modal-wrap')!
      fireEvent.mouseDown(wrapper)
      fireEvent.mouseUp(wrapper)
      fireEvent.click(wrapper)
      expect(screen.getByText(dialogName, { selector: '.ant-modal-title' }).closest('[role="dialog"]')).toBe(dialog)
      expect(input.value).toBe('200')
    }

    savedDetail = detail('200')
    reviewCurrent = false
    await act(async () => { pending.resolve(structuredClone(savedDetail)); await pending.promise })
    await closed(dialog)
    await waitFor(() => {
      expect(api.getResults.mock.calls.length).toBeGreaterThan(resultsBefore)
      expect(api.businessReview.mock.calls.length).toBeGreaterThan(reviewBefore)
    })
    expect(api.updateDocFields).toHaveBeenCalledExactlyOnceWith('FL12', 121, [{ field_key: field, value: '200' }])
    expect(api.verifyDocumentFields).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect((await ensureRuleRow(detailsDialog)).textContent).toContain('100')
    if (acceptsLaterDraft) {
      // Before: the actual 300 typed after submission is neither written nor
      // retained when reopening. This is not an assertion that old review=200.
      const reopened = await openCorrection(detailsDialog)
      expect(reopened.input.value).not.toBe('300')
      fireEvent.click(within(reopened.dialog).getByRole('button', { name: /^取\s*消$/ }))
      await closed(reopened.dialog)
    }
    await readSavedField(detailsDialog, '200')
  }, 180000)

  it('PATCH成功后立即确认保存，不等待只读审核刷新', async () => {
    mount()
    await ready()
    const detailsDialog = await openRuleDetails()
    const { dialog, input } = await openCorrection(detailsDialog)
    fireEvent.change(input, { target: { value: '200' } })

    const updated = detail('200')
    const pendingResults = deferred<CheckResult[]>()
    const pendingReview = deferred<typeof syntheticRun>()
    api.updateDocFields.mockResolvedValueOnce(structuredClone(updated))
    api.getResults.mockReturnValueOnce(pendingResults.promise)
    api.businessReview.mockReturnValueOnce(pendingReview.promise)

    fireEvent.click(within(dialog).getByRole('button', { name: '保存修改', exact: true }))
    await screen.findByText('字段已保存，原审核结果待更新；审核状态正在刷新。', {}, { timeout: 10000 })
    await closed(dialog)
    expect(api.updateDocFields).toHaveBeenCalledExactlyOnceWith('FL12', 121,
      [{ field_key: field, value: '200' }])
    expect(api.verifyDocumentFields).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()

    await act(async () => {
      pendingResults.resolve([structuredClone(rule)])
      pendingReview.resolve({ ...syntheticRun, task_code: 'FL12', is_current: false, findings: [] })
      await Promise.all([pendingResults.promise, pendingReview.promise])
    })
    await readSavedField(detailsDialog, '200')
    expect(api.updateDocFields).toHaveBeenCalledTimes(1)
    expect(api.verifyDocumentFields).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  }, 180000)

  it('明确PATCH失败后只读恢复保留200稿与弹窗，释放等待后可改250并明确重试', async () => {
    mount()
    await ready()
    const detailsDialog = await openRuleDetails()
    const { dialog, input } = await openCorrection(detailsDialog)
    fireEvent.change(input, { target: { value: '200' } })
    const pending = deferred<TaskDetail>()
    api.updateDocFields.mockReturnValueOnce(pending.promise)
    const detailReadsBefore = api.taskDetail.mock.calls.length
    fireEvent.click(within(dialog).getByRole('button', { name: '保存修改', exact: true }))
    await waitFor(() => expect(api.updateDocFields).toHaveBeenCalledExactlyOnceWith('FL12', 121,
      [{ field_key: field, value: '200' }]))
    await act(async () => {
      pending.reject(new Error('isolated explicit PATCH failure'))
      await pending.promise.catch(() => {})
    })
    await screen.findByText('字段保存响应未确认，已尝试读取最新结果；未重复提交，请核对后再操作。', {}, { timeout: 10000 })
    await waitFor(() => {
      expect(api.taskDetail.mock.calls.length).toBeGreaterThan(detailReadsBefore)
      expect(input.readOnly || input.disabled).toBe(false)
      expect(within(dialog).getByRole('button', { name: '保存修改', exact: true }).classList.contains('ant-btn-loading')).toBe(false)
    }, { timeout: 10000 })
    expect(screen.getByText(dialogName, { selector: '.ant-modal-title' }).closest('[role="dialog"]')).toBe(dialog)
    expect(input.value).toBe('200')
    expect((within(dialog).getByRole('button', { name: /^取\s*消$/ }) as HTMLButtonElement).disabled).toBe(false)
    expect(api.updateDocFields).toHaveBeenCalledTimes(1)
    fireEvent.change(input, { target: { value: '250' } })
    expect(input.value).toBe('250')
    savedDetail = detail('250')
    reviewCurrent = false
    api.updateDocFields.mockResolvedValueOnce(structuredClone(savedDetail))
    fireEvent.click(within(dialog).getByRole('button', { name: '保存修改', exact: true }))
    await closed(dialog)
    expect(api.updateDocFields).toHaveBeenCalledTimes(2)
    expect(api.updateDocFields).toHaveBeenNthCalledWith(2, 'FL12', 121, [{ field_key: field, value: '250' }])
    expect(api.verifyDocumentFields).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    await readSavedField(detailsDialog, '250')
  }, 180000)
})
