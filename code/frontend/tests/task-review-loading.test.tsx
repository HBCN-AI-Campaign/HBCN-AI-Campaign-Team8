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
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null }))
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
function mount(path = '/') {
  return render(<StrictMode><ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <TaskObjectView taskCode={detail.task_code} />
    </MemoryRouter>
  </App></ConfigProvider></StrictMode>)
}
async function switchTab(key: string) {
  fireEvent.click(document.querySelector<HTMLElement>(`[data-node-key="${key}"] [role="tab"]`)!)
  await waitFor(() => expect(document.querySelector(`[data-node-key="${key}"] [role="tab"]`)
    ?.getAttribute('aria-selected')).toBe('true'))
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
  it('补件页自动识别但等用户确认才提交；提交后显示排队并切回材料页', async () => {
    api.parseFiles.mockResolvedValue({ parse_run_id: 'receipt', documents: [{ doc_code: 'PI-1',
      type_code: 'PAYMENT_INSTRUCTION', type_label: '支付指令', source_filename: '补件.pdf',
      pdf_file: 'uploads/synthetic.pdf', fields: [] }] })
    api.supplementTask.mockImplementation(async () => {
      api.taskDetail.mockResolvedValue({ ...detail, status: 'pending' })
      api.businessReview.mockResolvedValue({ ...review, execution: { id: 'e'.repeat(32), job_id: 3,
        stage: 'review', status: 'queued', attempts: 0, retryable: false } })
      return { ...detail, status: 'pending' }
    })
    mount('/?tab=final')
    const submit = await screen.findByRole('button', { name: /确认提交补充/ })
    await waitFor(() => expect((submit as HTMLButtonElement).disabled).toBe(false))
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: {
      files: [new File(['isolated synthetic'], '补件.pdf', { type: 'application/pdf' })] } })
    await screen.findByText('识别完成，共 1 份补件单据，尚未提交审核', {}, { timeout: 10000 })
    expect(api.supplementTask).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    await waitFor(() => expect((submit as HTMLButtonElement).disabled).toBe(false))
    fireEvent.click(submit)
    await waitFor(() => expect(api.supplementTask).toHaveBeenCalledTimes(1))
    expect(api.supplementTask).toHaveBeenCalledWith('SYNTHETIC', expect.objectContaining({
      input_digest: 'synthetic-material-version', documents: [expect.objectContaining({ parse_run_id: 'receipt' })] }))
    await screen.findByText('已排队，等待后台处理')
    expect(document.querySelector('[data-node-key="parsing-evidence"] [role="tab"]')?.getAttribute('aria-selected')).toBe('true')
    expect(api.parseFiles).toHaveBeenCalledTimes(1)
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
    await screen.findByText('合成规则 pass-0')
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    await switchTab('final')
    if (role === 'operator') expect(screen.queryByText('当前材料版本未取得，请刷新后再操作。')).toBeNull()
    await switchTab('parsing-evidence')
    expect(screen.queryByRole('button', { name: '重新识别字段' })).toBeNull()
    await switchTab('review')
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    fireEvent.click(within(screen.getByRole('region', { name: '审核要点' })).getByRole('button', { name: '刷新' }))
    await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(2))
    await screen.findByText('合成规则 pass-0')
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
    await switchTab('final')
    expect((screen.getByRole('button', { name: /确认提交补充/ }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: '刷新当前审核' }))
    await waitFor(() => expect(screen.queryByText('当前审核状态读取失败，暂时无法确认结论')).toBeNull())
    await waitFor(() => expect((screen.getByRole('button', { name: /确认提交补充/ }) as HTMLButtonElement).disabled).toBe(false))
    await switchTab('review')
    expect(await screen.findByText('合成规则 pass-0')).toBeTruthy()
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.executionProgress).not.toHaveBeenCalled()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })

  it('polling on the final tab refreshes detail/results once at completion without a third review GET', async () => {
    const execution = { id: 'b'.repeat(32), job_id: 1, stage: 'review' as const,
      status: 'running' as const, attempts: 1, retryable: false }
    api.businessReview.mockResolvedValueOnce({ ...review, execution })
      .mockResolvedValue({ ...review, execution: { ...execution, status: 'completed' } })
    api.executionProgress.mockResolvedValue({ ...execution, status: 'completed' })
    mount('/?tab=final')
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
    await screen.findByText('合成规则 pass-0')
    await switchTab('parsing-evidence')
    fireEvent.click(screen.getByRole('button', { name: '重新识别字段' }))
    await waitFor(() => expect(api.refreshParsing).toHaveBeenCalledTimes(1))
    await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(2))
    await switchTab('review')
    expect(await screen.findByText('更新后的合成规则')).toBeTruthy()
    expect(screen.queryByText('合成规则 pass-0')).toBeNull()
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.runBusinessReview).not.toHaveBeenCalled()
  })
})
