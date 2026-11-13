import { StrictMode } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { syntheticRun } from './fixtures/synthetic-review'
import type { BusinessReviewRun } from '@/types'

const { api, auth } = vi.hoisted(() => ({
  api: { taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(), executionProgress: vi.fn(), refreshParsing: vi.fn(),
    runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn(), businessReviewAdvice: vi.fn(),
    downloadBusinessReviewProcessReport: vi.fn(), parseFiles: vi.fn(), supplementTask: vi.fn() },
  auth: { role: 'operator', displayName: 'isolated synthetic operator' },
}))
vi.mock('@/api', () => ({ api, http: { get: () => Promise.resolve({ data: {
  groups: [], versions: [], current: null, current_review: { is_current: false }, can_edit: false,
} }) },
  apiErrorMessage: (_error: unknown, fallback: string) => fallback }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: typeof auth) => unknown) => selector(auth) }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', async importOriginal => ({
  ...await importOriginal<typeof import('@/views/task-object/MaterialSidebar')>(),
  default: ({ canManageMaterials, onAddMaterial }: { canManageMaterials: boolean; onAddMaterial: () => void }) =>
    canManageMaterials ? <button onClick={onAddMaterial}>新增材料</button> : null,
}))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({
  useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }),
}))
import TaskObjectView from '@/views/TaskObjectView'

const detail = { id: 1, task_code: 'SYNTHETIC', status: 'need_supplement', borrower: 'synthetic',
  customer_no: null, customer_name: null, drawdown_currency: 'CNY', drawdown_amount: null,
  documents: [], result_counts: {} }
const review: BusinessReviewRun = { ...syntheticRun, task_code: detail.task_code,
  current_supplement_digest: 'synthetic-material-version', findings: syntheticRun.findings.slice(0, 1) }
function taskPage(taskCode = detail.task_code, path = '/') {
  return <StrictMode><ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <TaskObjectView taskCode={taskCode} />
    </MemoryRouter>
  </App></ConfigProvider></StrictMode>
}
function mount(path = '/') {
  return render(taskPage(detail.task_code, path))
}
async function switchTab(key: string) {
  fireEvent.click(document.querySelector<HTMLElement>(`[data-node-key="${key}"] [role="tab"]`)!)
  await waitFor(() => expect(document.querySelector(`[data-node-key="${key}"] [role="tab"]`)
    ?.getAttribute('aria-selected')).toBe('true'))
}
async function openDetails() {
  fireEvent.click(await screen.findByRole('button', { name: '深度思考', exact: true }))
  return within(await visibleDialog('审核明细'))
}
async function visibleDialog(name: string) {
  const title = await screen.findByText(name, { selector: '.ant-modal-title' })
  const dialog = title.closest<HTMLElement>('[role="dialog"]')!
  await waitFor(() => {
    expect(dialog).not.toBeNull()
    expect(dialog.getAttribute('aria-labelledby')).toBe(title.id)
    for (let node: HTMLElement | null = dialog; node; node = node.parentElement) {
      expect(node.hidden || node.getAttribute('aria-hidden') === 'true').toBe(false)
      expect(getComputedStyle(node).display).not.toBe('none')
      expect(getComputedStyle(node).visibility).not.toBe('hidden')
    }
  })
  return dialog
}
async function closeDialog(name: string) {
  const dialog = await visibleDialog(name)
  const wrapper = dialog.closest<HTMLElement>('.ant-modal-wrap')!
  fireEvent.click(within(dialog).getByRole('button', { name: 'Close', exact: true }))
  await waitFor(() => expect(dialog.isConnected && getComputedStyle(wrapper).display !== 'none').toBe(false))
}
async function openMaterials() {
  fireEvent.click(await screen.findByRole('button', { name: '新增材料', exact: true }))
  return within(await visibleDialog('新增材料或补充说明'))
}
beforeEach(() => {
  vi.clearAllMocks()
  auth.role = 'operator'
  api.taskDetail.mockResolvedValue(detail)
  api.getResults.mockResolvedValue([])
  api.businessReview.mockResolvedValue(review)
  api.executionProgress.mockResolvedValue(null)
})

describe('mounted task page and review panel share reads (isolated synthetic)', () => {
  it('shows distinct rule updates beside existing review actions until a read confirms they are applied', async () => {
    api.businessReview.mockResolvedValue({ ...review, updated_rule_ids: ['R17S01', 'R30S01', 'R17S01'] })
    mount()
    const affected = await screen.findByRole('button', { name: '重审受影响项', exact: true })
    await waitFor(() => expect((affected as HTMLButtonElement).disabled).toBe(false))
    const notice = screen.getByText('有2项规则已更新，重审后应用；历史结论保持原版本。')
    expect(screen.getAllByText(notice.textContent!)).toHaveLength(1)
    expect(screen.getByRole('button', { name: '全部重新审核', exact: true })).toBeTruthy()
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    expect(api.runBusinessReview).not.toHaveBeenCalled()

    api.businessReview.mockResolvedValue({ ...review, updated_rule_ids: [] })
    fireEvent.click(within(screen.getByRole('region', { name: '审核要点' })).getByRole('button', { name: '刷新', exact: true }))
    await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(screen.queryByText('有2项规则已更新，重审后应用；历史结论保持原版本。')).toBeNull())
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('新增材料先自动识别再明确保存；保存后待重审并切回材料页，不自动审核', async () => {
    api.parseFiles.mockResolvedValue({ parse_run_id: 'receipt', documents: [{ doc_code: 'PI-1',
      type_code: 'PAYMENT_INSTRUCTION', type_label: '支付指令', source_filename: '补件.pdf',
      pdf_file: 'uploads/synthetic.pdf', fields: [] }] })
    api.supplementTask.mockImplementation(async () => {
      api.taskDetail.mockResolvedValue({ ...detail, status: 'pending' })
      api.businessReview.mockResolvedValue({ ...review, is_current: false,
        current_supplement_digest: 'synthetic-material-version-after-save' })
      return { ...detail, status: 'pending' }
    })
    mount()
    const materials = await openMaterials()
    const submit = materials.getByRole('button', { name: /保存材料与说明/ })
    await waitFor(() => expect((submit as HTMLButtonElement).disabled).toBe(false))
    const file = new File(['isolated synthetic'], '补件.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByRole('dialog', { name: '新增材料或补充说明' }).querySelector('input[type="file"]')!, { target: { files: [file] } })
    await materials.findByText('识别完成，共 1 份补件单据，尚未保存', {}, { timeout: 10000 })
    expect(api.supplementTask).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    await waitFor(() => expect((submit as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(submit)
    await waitFor(() => expect(api.supplementTask).toHaveBeenCalledTimes(1))
    expect(api.supplementTask).toHaveBeenCalledWith('SYNTHETIC', expect.objectContaining({
      input_digest: 'synthetic-material-version', documents: [expect.objectContaining({ parse_run_id: 'receipt' })] }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '新增材料或补充说明' })).toBeNull())
    expect(document.querySelector('[data-node-key="parsing-evidence"] [role="tab"]')?.getAttribute('aria-selected')).toBe('true')
    expect(api.parseFiles).toHaveBeenCalledTimes(1)
    expect(api.parseFiles.mock.calls[0][0][0]).toBe(file)
    await switchTab('review')
    expect(await screen.findByText('材料已修改，原审核结果待更新。')).toBeTruthy()
    expect(screen.queryByText('已排队，等待后台处理')).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('解析切换为审核后更新同一任务详情，不依赖执行ID保持不变', async () => {
    const parse = { id: 'c'.repeat(32), job_id: 2, stage: 'parse' as const,
      status: 'running' as const, attempts: 1, retryable: false }
    api.businessReview.mockResolvedValueOnce({ ...review, status: 'not_run', is_current: false,
      findings: [], execution: parse })
      .mockResolvedValue({ ...review, execution: { ...parse, id: 'd'.repeat(32), stage: 'review', status: 'completed' } })
    api.executionProgress.mockResolvedValue({ ...parse, id: 'd'.repeat(32), stage: 'review', status: 'completed' })
    mount()
    await screen.findByText('正在解析材料')
    const initialReads = api.taskDetail.mock.calls.length
    api.taskDetail.mockResolvedValue({ ...detail, borrower: 'Synthetic parsed borrower' })
    await waitFor(() => expect(api.taskDetail).toHaveBeenCalledTimes(initialReads + 1), { timeout: 6000 })
    await screen.findByText('Synthetic parsed borrower', { selector: 'h3' })
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.executionProgress).toHaveBeenCalledTimes(1)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it.each(['operator', 'reviewer'])('%s: initial/results/tab loads use one GET; explicit refresh uses one more', async role => {
    auth.role = role
    if (role === 'reviewer') api.businessReview.mockResolvedValue({ ...review,
      decision_model: { ...review.decision_model, field_resolution: { errors: [{ code: 'SYNTHETIC_FIELD_FAILURE' }] } } })
    mount()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    const details = await openDetails()
    expect(await details.findByText('合成规则 pass-0')).toBeTruthy()
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    await closeDialog('审核明细')
    expect(screen.getByRole('region', { name: '回复邮件' })).toBeTruthy()
    if (role === 'operator') {
      await openMaterials()
      expect(screen.queryByText('当前材料版本未取得，请刷新后再操作。')).toBeNull()
      await closeDialog('新增材料或补充说明')
    }
    await switchTab('parsing-evidence')
    expect(screen.queryByRole('button', { name: '重新识别并继续审核' })).toBeNull()
    await switchTab('review')
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    fireEvent.click(within(screen.getByRole('region', { name: '审核要点' })).getByRole('button', { name: '刷新' }))
    await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(2))
    expect(await (await openDetails()).findByText('合成规则 pass-0')).toBeTruthy()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect(api.resolveBusinessReview).not.toHaveBeenCalled()
    if (role === 'operator') expect(screen.queryByRole('button', { name: /开始初审|重试审核/ })).toBeNull()
  })

  it('one failed read leaves conclusions unavailable; refresh restores the existing review without executing it', async () => {
    let reject!: (reason: Error) => void
    api.businessReview.mockReturnValueOnce(new Promise((_resolve, no) => { reject = no })).mockResolvedValue(review)
    mount()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    await act(async () => reject(new Error('synthetic timeout')))
    expect(await screen.findByText('当前审核状态读取失败，暂时无法确认结论')).toBeTruthy()
    expect(screen.queryByText('合成规则 pass-0')).toBeNull()
    const materials = await openMaterials()
    expect((materials.getByRole('button', { name: /保存材料与说明/ }) as HTMLButtonElement).disabled).toBe(true)
    await closeDialog('新增材料或补充说明')
    fireEvent.click(screen.getByRole('button', { name: '刷新当前审核' }))
    await waitFor(() => expect(screen.queryByText('当前审核状态读取失败，暂时无法确认结论')).toBeNull())
    const restoredMaterials = await openMaterials()
    await waitFor(() => expect((restoredMaterials.getByRole('button', { name: /保存材料与说明/ }) as HTMLButtonElement).disabled).toBe(false))
    await closeDialog('新增材料或补充说明')
    expect(await (await openDetails()).findByText('合成规则 pass-0')).toBeTruthy()
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.executionProgress).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('polling on the evidence tab refreshes detail/results once at completion without a third review GET', async () => {
    const execution = { id: 'b'.repeat(32), job_id: 1, stage: 'review' as const,
      status: 'running' as const, attempts: 1, retryable: false }
    api.businessReview.mockResolvedValueOnce({ ...review, execution })
      .mockResolvedValue({ ...review, execution: { ...execution, status: 'completed' } })
    api.executionProgress.mockResolvedValue({ ...execution, status: 'completed' })
    mount('/?tab=parsing-evidence')
    await screen.findByText('正在审核材料')
    const initialDetailReads = api.taskDetail.mock.calls.length
    await waitFor(() => expect(api.taskDetail).toHaveBeenCalledTimes(initialDetailReads + 1), { timeout: 6000 })
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.executionProgress).toHaveBeenCalledTimes(1)
    expect(api.getResults).toHaveBeenCalledTimes(initialDetailReads + 1)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('a material mutation refreshes review once, independently of the results array replacement', async () => {
    auth.role = 'operator'
    api.businessReview.mockResolvedValue({ ...review, decision_model: { ...review.decision_model,
      field_resolution: { errors: [{ code: 'SYNTHETIC_FIELD_FAILURE' }] } } })
    const next: BusinessReviewRun = { ...review, run_id: 99,
      findings: review.findings.map(finding => ({ ...finding, rule_name: '更新后的合成规则' })),
      execution: { id: 'c'.repeat(32), job_id: 2, stage: 'refresh', status: 'completed', attempts: 1, retryable: false } }
    api.refreshParsing.mockImplementation(async () => {
      api.businessReview.mockResolvedValue(next)
      return { status: 'changed', task: detail, changed: true,
        field_resolution: { errors: [{ code: 'SYNTHETIC_FIELD_FAILURE' }], model_trace: [] } }
    })
    mount()
    expect(await (await openDetails()).findByText('合成规则 pass-0')).toBeTruthy()
    await closeDialog('审核明细')
    await switchTab('parsing-evidence')
    fireEvent.click(screen.getByRole('button', { name: '重新识别并继续审核' }))
    await waitFor(() => expect(api.refreshParsing).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(2))
    await switchTab('review')
    expect(await (await openDetails()).findByText('更新后的合成规则')).toBeTruthy()
    expect(screen.queryByText('合成规则 pass-0')).toBeNull()
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('recovers a header review response lost to a network failure with one GET and never reposts', async () => {
    const queued = { id: 'f'.repeat(32), job_id: 4, stage: 'review' as const,
      status: 'queued' as const, attempts: 0, retryable: false }
    api.businessReview.mockResolvedValueOnce(review).mockResolvedValue({ ...review, execution: queued })
    api.executionProgress.mockResolvedValue(queued)
    api.runBusinessReview.mockRejectedValueOnce(new Error('synthetic response connection lost'))
    mount()
    const all = await screen.findByRole('button', { name: '全部重新审核' })
    await waitFor(() => expect((all as HTMLButtonElement).disabled).toBe(false))
    const initialReads = api.businessReview.mock.calls.length
    expect(initialReads).toBe(1)
    fireEvent.click(all)
    await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(initialReads + 1))
    await screen.findByText('已排队，等待后台处理')
    expect((screen.getByRole('button', { name: '全部重新审核' }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '重审受影响项' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByText('审核未启动，请重试。')).toBeNull()
    expect(api.runBusinessReview).toHaveBeenCalledTimes(1)
    expect(api.runBusinessReview).toHaveBeenCalledWith(detail.task_code, undefined, undefined, { review_mode: 'all' })
  })

  it('does not carry a pending header review busy state across task parameters or release the new request early', async () => {
    let finishA!: (value: BusinessReviewRun) => void
    let finishB!: (value: BusinessReviewRun) => void
    const pendingA = new Promise<BusinessReviewRun>(resolve => { finishA = resolve })
    const pendingB = new Promise<BusinessReviewRun>(resolve => { finishB = resolve })
    api.taskDetail.mockImplementation(async code => ({ ...detail, task_code: code, borrower: `Synthetic ${code}` }))
    api.businessReview.mockImplementation(async code => ({ ...review, task_code: code }))
    api.runBusinessReview.mockImplementation(code => code === 'A' ? pendingA : pendingB)
    const mounted = render(taskPage('A'))
    const allA = await screen.findByRole('button', { name: '全部重新审核' })
    await waitFor(() => expect((allA as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(allA)
    await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledTimes(1))
    mounted.rerender(taskPage('B'))
    await screen.findByText('Synthetic B', { selector: 'h3' })
    const allB = await screen.findByRole('button', { name: /全部重新审核/ })
    await waitFor(() => {
      expect((allB as HTMLButtonElement).disabled).toBe(false)
      expect(allB.classList.contains('ant-btn-loading')).toBe(false)
    })
    fireEvent.click(allB)
    await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledTimes(2))
    expect(api.runBusinessReview).toHaveBeenLastCalledWith('B', undefined, undefined, { review_mode: 'all' })
    await act(async () => finishA({ ...review, task_code: 'A', run_id: 70 }))
    expect(screen.getByText('Synthetic B', { selector: 'h3' })).toBeTruthy()
    expect(allB.classList.contains('ant-btn-loading')).toBe(true)
    fireEvent.click(allB)
    expect(api.runBusinessReview).toHaveBeenCalledTimes(2)
    await act(async () => finishB({ ...review, task_code: 'B', run_id: 71 }))
    await waitFor(() => expect(allB.classList.contains('ant-btn-loading')).toBe(false))
  })
})
