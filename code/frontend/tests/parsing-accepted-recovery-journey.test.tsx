import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BusinessReviewRun, CheckResult, DocumentOut, ExecutionInfo, RefreshParsingResponse, TaskDetail } from '@/types'
import { syntheticRun } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  refreshParsing: vi.fn(), executionProgress: vi.fn(), runBusinessReview: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(), api,
  http: { get: async () => ({ data: { task_code: 'FE15', required: false, confirmed: true,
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
vi.mock('@/views/task-object/MaterialSidebar', async original => ({
  ...await original<typeof import('@/views/task-object/MaterialSidebar')>(), default: () => null,
}))
// Real TaskView, useChecks, useBusinessReview, ExecutionProgress,
// ParsingEvidencePanel, summary, legacy result Table and controlled Modal.
// No synthetic recovery button, callback invocation or fake valid review DTO.
import TaskObjectView from '@/views/TaskObjectView'

const amount = 'FE15_AMOUNT'
const label = '受理恢复金额'
const errorCode = 'SDK_FIELD_RESOLUTION_UNAVAILABLE'
const readWarning = '字段处理接口已返回，审核状态暂未刷新；请刷新任务核对结果，勿重复提交。'
function execution(status: ExecutionInfo['status']): ExecutionInfo {
  return { id: 'isolated-refresh-fe15', job_id: 151, stage: 'refresh', status, attempts: 1, retryable: false }
}
function detail(value = '100', state?: ExecutionInfo['status']): TaskDetail {
  const machine = { key: amount, label, value, kind: 'text', confidence: 1 }
  const document: DocumentOut = { id: 151, doc_code: 'FACILITY_LETTER-01', type_code: 'FACILITY_LETTER',
    pdf_file: 'uploads/isolated/fe15.pdf', fields: { [amount]: value,
      _parsing: { fields: { [amount]: { machine } } },
      // A completed execution may keep an independent failed reference field;
      // amount can update without erasing the real partial technical diagnosis.
      _parsing_current: { fields: { [amount]: { machine } }, field_resolution: { errors: [{
        id: 'FACILITY_LETTER-01:FE15_REFERENCE', code: errorCode,
      }] } } }, field_sources: {}, field_decisions: {
        [amount]: { working_value: value, verification_status: 'needs_review' },
      } }
  return { id: 151, task_code: 'FE15', borrower: '受理恢复隔离客户', submitted_by: 1,
    status: state === 'queued' || state === 'running' ? 'ai_reviewing' : 'pending',
    execution: state ? execution(state) : null, documents: [document], result_counts: {} } as TaskDetail
}
function review(final = false, state?: ExecutionInfo['status']): BusinessReviewRun {
  return { ...syntheticRun, task_code: 'FE15', run_id: final ? 152 : 151, is_current: true,
    findings: [], execution: state ? execution(state) : null }
}
function result(final = false): CheckResult {
  return { rule_id: 'FE15-rule', rule_name: '受理恢复结果比较', rule_no: 1, sub_no: 1,
    rule_no_name: '受理恢复结果比较', dimension: 'A', status: 'pass', why: '离线真实结果消费', suggestion: '',
    detail: [[final ? '最新规则结果金额' : '原规则结果金额', final ? '400' : '100', '', null]] }
}
function receipt(queued: boolean): RefreshParsingResponse {
  return { status: queued ? 'queued' : 'noop', changed: false, task_code: 'FE15', task_id: 151,
    ...(queued ? { execution: execution('queued') } : {}), task: detail('100', queued ? 'queued' : undefined) }
}
function mount() {
  return render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/tasks/FE15?tab=parsing-evidence']}
      future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><TaskObjectView taskCode="FE15" /></MemoryRouter>
  </App></ConfigProvider>)
}
async function start() {
  await screen.findByRole('button', { name: `${label} 展开` }, { timeout: 10000 })
  await waitFor(() => expect(document.querySelector('[aria-busy="true"]')).toBeNull(), { timeout: 10000 })
  const retry = screen.getByRole('button', { name: '重新识别并继续审核', exact: true }) as HTMLButtonElement
  expect(retry.disabled).toBe(false)
  fireEvent.click(retry)
  await screen.findByText(readWarning, {}, { timeout: 10000 })
  expect(api.refreshParsing).toHaveBeenCalledExactlyOnceWith('FE15', undefined)
  return retry
}
async function waitOnePollWindow() {
  // Use actual existing 1500ms polling, after the real user entry settled.
  // No fake timers or modified product intervals are needed for this fixture.
  await act(async () => { await new Promise(resolve => window.setTimeout(resolve, 2100)) })
}
async function assertAmount(value: string) {
  const head = screen.getByRole('button', { name: `${label} 展开` })
  fireEvent.click(head)
  await waitFor(() => expect((screen.getByRole('textbox', { name: `${label} 当前值` }) as HTMLInputElement).value).toBe(value),
    { timeout: 10000 })
}
async function assertNewResult() {
  fireEvent.click(screen.getByRole('tab', { name: /智能审核/ }))
  fireEvent.click(await screen.findByRole('button', { name: '深度思考', exact: true }))
  const title = await screen.findByText('审核明细', { selector: '.ant-modal-title' })
  const dialog = title.closest<HTMLElement>('[role="dialog"]')!
  const group = await within(dialog).findByText('受理恢复结果比较')
  const header = group.closest<HTMLElement>('[role="button"]')!
  if (header.getAttribute('aria-expanded') === 'false') fireEvent.click(header)
  const row = await within(dialog).findByText('最新规则结果金额')
  expect(row.closest('tr')?.textContent).toContain('400')
  expect(within(dialog).queryByText('原规则结果金额')).toBeNull()
}

beforeEach(() => {
  vi.resetAllMocks()
  api.taskDetail.mockResolvedValue(detail())
  api.getResults.mockResolvedValue([result()])
  api.businessReview.mockResolvedValue(review())
  api.executionProgress.mockResolvedValue(execution('completed'))
})

describe('重新识别受理后的原自动只读恢复链（真实TaskView/hooks/进度，离线API）', () => {
  it('queued受理后首审核GET临时失败，首次自动恢复直接终态仍读新字段/结果且保局部诊断', async () => {
    let terminalRead = false
    api.refreshParsing.mockResolvedValue(receipt(true))
    api.businessReview.mockResolvedValueOnce(review())
      .mockRejectedValueOnce(new Error('isolated transient first review GET failure'))
      .mockImplementation(async () => { terminalRead = true; return review(true, 'completed') })
    api.taskDetail.mockImplementation(async () => detail(terminalRead ? '400' : '100', terminalRead ? 'completed' : undefined))
    api.getResults.mockImplementation(async () => [result(terminalRead)])
    mount()
    const retry = await start()
    await waitOnePollWindow()
    const recovered = api.businessReview.mock.calls.length >= 3
    expect.soft(recovered, 'accepted queued refresh must retain its automatic read after a transient first GET failure').toBe(true)
    if (!recovered) {
      // Effective before: actual accepted task.execution stays queued, the real
      // write entry remains blocked, and the old actual field remains 100.
      expect(api.businessReview).toHaveBeenCalledTimes(2)
      expect(api.taskDetail).toHaveBeenCalledTimes(1)
      expect(screen.getByText(readWarning)).toBeTruthy()
      expect(retry.disabled).toBe(true)
      await assertAmount('100')
      expect(api.runBusinessReview).not.toHaveBeenCalled()
      return
    }
    await waitFor(() => expect(api.taskDetail.mock.calls.length).toBeGreaterThan(1), { timeout: 10000 })
    await waitFor(() => expect((screen.getByRole('button', { name: '重新识别并继续审核' }) as HTMLButtonElement).disabled).toBe(false), { timeout: 10000 })
    await assertAmount('400')
    expect(screen.getByText('字段识别存在技术失败')).toBeTruthy()
    fireEvent.click(screen.getByText('字段处理技术诊断'))
    expect(await screen.findByText(`FACILITY_LETTER-01:FE15_REFERENCE · ${errorCode}`)).toBeTruthy()
    expect(screen.queryByLabelText('执行进度')).toBeNull()
    await assertNewResult()
    expect(api.businessReview).toHaveBeenCalledTimes(3)
    expect(api.executionProgress).not.toHaveBeenCalled() // first restored snapshot was already terminal
    expect(api.refreshParsing).toHaveBeenCalledExactlyOnceWith('FE15', undefined)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  }, 180000)

  it('同步noop无execution不播种自动读取，首GET暂失后由真实刷新按钮恢复且不重发POST', async () => {
    api.refreshParsing.mockResolvedValue(receipt(false))
    api.businessReview.mockResolvedValueOnce(review())
      .mockRejectedValueOnce(new Error('isolated synchronous response followup GET failure'))
      .mockResolvedValue(review())
    mount()
    const retry = await start()
    await waitOnePollWindow()
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.executionProgress).not.toHaveBeenCalled()
    expect(retry.disabled).toBe(false)
    expect(screen.queryByLabelText('执行进度')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '刷新状态', exact: true }))
    await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(3), { timeout: 10000 })
    await waitFor(() => expect(document.querySelector('[aria-busy="true"]')).toBeNull(), { timeout: 10000 })
    expect(screen.queryByText('当前审核状态读取失败，暂时无法确认结论')).toBeNull()
    await assertAmount('100')
    expect(api.refreshParsing).toHaveBeenCalledExactlyOnceWith('FE15', undefined)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  }, 180000)
})
