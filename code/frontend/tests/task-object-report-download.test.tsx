import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { StrictMode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { oldRuleResults, syntheticFinding, syntheticRun } from './fixtures/synthetic-review'
import serverVersions from './fixtures/review-version.synthetic.json'
import type { TaskMailSnapshot } from '../src/views/task-object/taskMailTypes'
import type { BusinessReviewVersion } from '../src/types'

const authRole = vi.hoisted(() => ({ value: 'reviewer' }))
const { downloadProcessReport, businessReview, taskDetail, getResults, refreshParsing, completeTask, exportExcel, mailGet, httpGet } = vi.hoisted(() => ({
  completeTask: vi.fn(), exportExcel: vi.fn(), mailGet: vi.fn(), httpGet: vi.fn(),
  downloadProcessReport: vi.fn(),
  businessReview: vi.fn(),
  taskDetail: vi.fn(),
  getResults: vi.fn(),
  refreshParsing: vi.fn(),
}))

vi.mock('@/api', async importOriginal => ({
  ...await importOriginal<typeof import('@/api')>(),
  http: { get: httpGet },
  api: {
    businessReview,
    taskDetail,
    getResults,
    refreshParsing,
    completeTask,
    downloadBusinessReviewProcessReport: downloadProcessReport,
  },
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: Object.assign((selector: (state: { role: string; displayName: string }) => unknown) =>
    selector({ role: authRole.value, displayName: '测试审核员' }), { getState: () => ({ token: 'isolated-token', role: authRole.value }) }),
}))
vi.mock('@/supportingExport', () => ({ downloadSupportingMaterialsExcel: exportExcel }))
vi.mock('@/views/task-object/taskMailApi', () => ({ taskMailApi: { get: mailGet, version: vi.fn(), save: vi.fn(), sync: vi.fn(), review: vi.fn() } }))

vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: (props: { replacementTarget?: { doc_code: string } }) => <div data-testid="material-upload">{props.replacementTarget?.doc_code ?? 'new-material'}</div> }))
vi.mock('@/views/task-object/MaterialSidebar', async importOriginal => ({
  ...await importOriginal<typeof import('@/views/task-object/MaterialSidebar')>(),
  default: (props: { canManageMaterials?: boolean; onAddMaterial?: () => void }) => props.canManageMaterials ? <button onClick={props.onAddMaterial}>新增材料测试入口</button> : null,
}))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
const panelSnapshot = vi.hoisted(() => ({ changed: null as null | ((run: typeof syntheticRun) => void), review: null as null | typeof syntheticRun }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: (props: { review: typeof syntheticRun; onReviewChanged: (run: typeof syntheticRun) => void }) => {
  panelSnapshot.review = props.review
  panelSnapshot.changed = props.onReviewChanged
  return null
} }))

vi.mock('@/views/task-object/hooks/usePdfLocator', () => ({
  usePdfLocator: () => ({
    pdfVisible: false,
    pdfSource: null,
    pdfMode: 'locate',
    pdfDocuments: [],
    locateRow: vi.fn(),
    locateDocField: vi.fn(),
    viewDoc: vi.fn(),
    browseDocument: vi.fn(),
    selectDocument: vi.fn(),
    close: vi.fn(),
  }),
}))

vi.mock('@/views/task-object/hooks/useSupplement', () => ({
  useSupplement: () => ({
    supping: false,
    suppNote: '',
    setSuppNote: vi.fn(),
    suppDocuments: [],
    setSuppDocuments: vi.fn(),
    parsing: false,
    inputDigest: '',
    fieldVal: (_docCode: string, _key: string, value: unknown) => String(value ?? ''),
    setField: vi.fn(),
    doSupplement: vi.fn(),
  }),
}))

vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({
  useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }),
}))

import TaskObjectView from '@/views/TaskObjectView'

function mountTask(path = '/') {
  return render(
    <StrictMode>
      <ConfigProvider theme={{ token: { motion: false } }}>
        <App>
          <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
            <TaskObjectView taskCode="2026-0006" />
          </MemoryRouter>
        </App>
      </ConfigProvider>
    </StrictMode>,
  )
}

function tab(key: string) {
  const element = document.querySelector<HTMLElement>(`[data-node-key="${key}"] [role="tab"]`)
  expect(element).not.toBeNull()
  return element!
}

function expectActive(key: string) {
  const selected = tab(key)
  expect(selected.getAttribute('aria-selected')).toBe('true')
  expect(document.querySelectorAll('[role="tab"][aria-selected="true"]')).toHaveLength(1)
  const panel = document.getElementById(selected.getAttribute('aria-controls')!)
  expect(panel, `selected tab: ${selected.outerHTML}`).not.toBeNull()
  expect(panel?.getAttribute('aria-labelledby')).toBe(selected.id)
  expect(panel?.classList.contains('ant-tabs-tabpane-active')).toBe(true)
  expect(panel?.getAttribute('aria-hidden')).not.toBe('true')
  return panel!
}

// The previous suite exercised a removed final tab, locally fabricated mail and
// process-report UI. This suite follows the integrated two-tab workspace and the
// persisted mail contract; transport cancellation remains in api-cancel-silent.
const task = { id: 6, task_code: '2026-0006', status: 'to_recheck', borrower: '测试客户',
  customer_name: '测试客户', customer_no: 'C-0006', drawdown_currency: 'CNY',
  drawdown_amount: '100', documents: [], result_counts: {} }
const mail: TaskMailSnapshot = {
  current: { id: 7, task_id: 6, parent_version_id: null, review_run_id: 6, input_hash: 'saved-mail-input',
    findings_hash: 'saved-findings', origin: 'maker', actor_id: 1, changes_summary: '已保存正式邮件',
    created_at: '2026-11-10T12:00:00Z', language: 'zh', recipient: 'isolated@example.test',
    subject: '已保存主题', body: '已保存的正式正文，不从当前结论临时拼接。' },
  versions: [], current_review: { run_id: 6, input_hash: 'saved-mail-input', findings_hash: 'saved-findings', is_current: true },
  task_input_hash: 'saved-mail-input', sync_status: 'synced', sync_error: null,
  reviewed: false, review_record: null, can_edit: false, can_review: true,
}
async function ready() {
  await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
  await waitFor(() => expect(panelSnapshot.review).not.toBeNull())
}

describe('integrated task workspace and its saved exports', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    authRole.value = 'reviewer'; panelSnapshot.review = null; panelSnapshot.changed = null
    taskDetail.mockResolvedValue(structuredClone(task)); getResults.mockResolvedValue([])
    businessReview.mockResolvedValue({ ...syntheticRun, task_code: task.task_code,
      findings: [syntheticFinding('pass')] })
    mailGet.mockResolvedValue(structuredClone(mail)); exportExcel.mockResolvedValue(undefined)
    httpGet.mockImplementation(async (url: string) => ({ data: url.endsWith('/associations')
      ? { task_code: task.task_code, required: false, confirmed: false, status: 'not_required', groups: [], materials: [], events: [] }
      : [] }))
    Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:test-export') })
    Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  })

  it('material modal opens from the material entry even before any review exists', async () => {
    authRole.value = 'operator'
    taskDetail.mockResolvedValue({ ...task, status: 'pending' })
    businessReview.mockRejectedValue(new Error('no review response yet'))
    mountTask('/tasks/2026-0006')
    fireEvent.click(await screen.findByRole('button', { name: '新增材料测试入口' }))
    expect(await screen.findByRole('dialog', { name: '新增材料或补充说明' })).toBeTruthy()
    expect(screen.getByTestId('material-upload').textContent).toBe('new-material')
    expect(screen.getByText('当前材料版本未取得，请刷新后再操作。')).toBeTruthy()
  })

  it.each(['recorded', 'legacy'] as const)('exports the saved mail identity even when current rule metadata is %s', async kind => {
    const binding = serverVersions[kind] as BusinessReviewVersion
    businessReview.mockResolvedValue({ ...syntheticRun, run_id: 45, review_version: binding,
      findings: [syntheticFinding('needs_review', 'newer-review')] })
    mountTask('/tasks/2026-0006?tab=final')
    const body = await screen.findByRole('textbox', { name: '正式邮件正文' }) as HTMLTextAreaElement
    await waitFor(() => expect(body.value).toBe(mail.current!.body))
    expect(body.readOnly).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: '下载邮件草稿 .eml' }))
    expect(HTMLAnchorElement.prototype.click).toHaveBeenCalledTimes(1)
    const link = vi.mocked(HTMLAnchorElement.prototype.click).mock.instances[0] as HTMLAnchorElement
    expect(link.download).toBe('2026-0006-mail-v7.eml')
    const blob = vi.mocked(URL.createObjectURL).mock.calls[0][0] as Blob
    const eml = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader(); reader.onload = () => resolve(String(reader.result)); reader.onerror = reject; reader.readAsText(blob)
    })
    expect(eml).toContain('X-Unsent: 1')
    expect(eml).toContain('X-HBCN-Review-Run: 6')
    expect(eml).toContain('X-HBCN-Review-Input-Hash: saved-mail-input')
    expect(eml).toContain('X-HBCN-Review-Rule-Snapshot-Status: not_recorded')
    expect(eml).not.toContain('X-HBCN-Review-Run: 45')
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:test-export')
    expect(downloadProcessReport).not.toHaveBeenCalled()
  })

  it('keeps only two tabs and embeds the saved reply in the review page', async () => {
    mountTask('/tasks/2026-0006?tab=final'); await ready()
    expectActive('review')
    expect(document.querySelectorAll('[role="tab"]')).toHaveLength(2)
    expect(screen.queryByRole('tab', { name: /回复邮件/ })).toBeNull()
    expect(await screen.findByRole('textbox', { name: '正式邮件正文' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: '回复邮件' })).toBeTruthy()
  })

  it('shows a read failure and disables case actions until detail is refreshed', async () => {
    taskDetail.mockRejectedValue(new Error('isolated read unavailable'))
    mountTask(); await screen.findByText('任务详情暂不可用')
    expect((screen.getByRole('button', { name: /关闭归档/ }) as HTMLButtonElement).disabled).toBe(true)
    expect((screen.getByRole('button', { name: '导出明细' }) as HTMLButtonElement).disabled).toBe(true)
    taskDetail.mockResolvedValue(task)
    fireEvent.click(screen.getByRole('button', { name: '刷新任务详情' }))
    await waitFor(() => expect(screen.queryByText('任务详情暂不可用')).toBeNull())
    expect((screen.getByRole('button', { name: '导出明细' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('refreshes only failed rule reads while retaining independent mail and review', async () => {
    getResults.mockRejectedValue(new Error('isolated results timeout'))
    mountTask(); await screen.findByText('规则比对读取失败')
    expect(await screen.findByRole('textbox', { name: '正式邮件正文' })).toBeTruthy()
    const detailReads = taskDetail.mock.calls.length, reviewReads = businessReview.mock.calls.length
    getResults.mockResolvedValue([])
    fireEvent.click(screen.getByRole('button', { name: '刷新核对结果' }))
    await waitFor(() => expect(screen.queryByText('规则比对读取失败')).toBeNull())
    expect(taskDetail).toHaveBeenCalledTimes(detailReads); expect(businessReview).toHaveBeenCalledTimes(reviewReads)
  })

  it('accepts queued field recognition without reporting a missing-result failure', async () => {
    authRole.value = 'operator'
    const detail = { ...task, status: 'pending' }
    taskDetail.mockResolvedValue(detail)
    const snapshot = { ...syntheticRun, is_current: false, findings: [], decision_model: {
      status: 'partial', threshold: .9, field_resolution: { errors: [{ code: 'ISOLATED_PREVIOUS_ERROR' }] },
    } }
    businessReview.mockResolvedValue(snapshot)
    refreshParsing.mockImplementation(async () => {
      const execution = { id: 'a'.repeat(32), job_id: 1, stage: 'refresh', status: 'queued', attempts: 0, retryable: false }
      businessReview.mockResolvedValue({ ...snapshot, execution })
      return { status: 'queued', task: detail, task_code: detail.task_code, task_id: detail.id, changed: false, execution }
    })
    mountTask(); await ready(); fireEvent.click(tab('parsing-evidence'))
    fireEvent.click(await screen.findByRole('button', { name: '重新识别并继续审核' }))
    await screen.findByText('已排队，等待后台处理')
    expect(refreshParsing).toHaveBeenCalledExactlyOnceWith('2026-0006', undefined)
    expect((screen.getByRole('button', { name: '重新识别并继续审核' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByText(/未收到可确认的 AI 字段处理结果/)).toBeNull()
  })

  it.each([
    { name: '原规则fail计数不阻挡当前结果', raw: oldRuleResults, findings: [syntheticFinding('pass')], current: true, disabled: false },
    { name: '原规则空表不另设门槛', raw: [], findings: [syntheticFinding('pass')], current: true, disabled: false },
    { name: '后端未要求处置不从fail再裁决', raw: oldRuleResults, findings: [{ ...syntheticFinding('fail'), requires_resolution: false }], current: true, disabled: false },
    { name: '硬边界原因仍阻挡', raw: [], findings: [{ ...syntheticFinding('pass'), completion_blocked_reason: '隔离硬边界原因' }], current: true, disabled: true },
    { name: '后端未处置项仍阻挡', raw: [], findings: [syntheticFinding('needs_review')], current: true, disabled: true },
    { name: '失效审核版本仍阻挡', raw: [], findings: [syntheticFinding('pass')], current: false, disabled: true },
    { name: '空审核结果不认定完成', raw: [], findings: [], current: true, disabled: true },
  ])('归档遵循当前版本与后端原因：$name', async ({ raw, findings, current, disabled }) => {
    businessReview.mockResolvedValue({ ...syntheticRun, status: disabled ? 'needs_review' : 'ready_for_approval', is_current: current, findings })
    getResults.mockResolvedValue(raw)
    mountTask(); await ready()
    expect((screen.getByRole('button', { name: /关闭归档/ }) as HTMLButtonElement).disabled).toBe(disabled)
    expect(completeTask).not.toHaveBeenCalled()
  })

  it('records archive only after the checker explicitly confirms the dialog', async () => {
    completeTask.mockResolvedValue({ ...task, status: 'completed' })
    mountTask(); await ready()
    fireEvent.click(screen.getByRole('button', { name: /关闭归档/ }))
    const dialog = await screen.findByRole('dialog', { name: '关闭并归档当前任务' })
    expect(completeTask).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '确认归档' }))
    await waitFor(() => expect(completeTask).toHaveBeenCalledExactlyOnceWith('2026-0006', ''))
    expect(dialog.textContent).toContain('此操作不执行实际放款')
  })

  it('does not let an earlier parent GET replace a newer panel snapshot', async () => {
    const pending: ((run: typeof syntheticRun) => void)[] = []
    businessReview.mockImplementation(() => new Promise(resolve => pending.push(resolve)))
    mountTask(); await waitFor(() => expect(pending.length).toBeGreaterThan(0))
    await waitFor(() => expect(panelSnapshot.changed).toBeTypeOf('function'))
    const newer = { ...syntheticRun, run_id: 46, task_code: task.task_code, findings: [syntheticFinding('pass')] }
    act(() => panelSnapshot.changed!(newer))
    expect(panelSnapshot.review?.run_id).toBe(46)
    await act(async () => { pending.forEach(resolve => resolve({ ...syntheticRun, task_code: task.task_code })) })
    expect(panelSnapshot.review?.run_id).toBe(46)
    expect(panelSnapshot.review?.findings).toEqual(newer.findings)
  })

  it.each([true, false])('exports only the HSBC Excel when review current=%s', async current => {
    businessReview.mockResolvedValue({ ...syntheticRun, is_current: current })
    mountTask(); await ready()
    expect(screen.getAllByRole('button', { name: '导出明细' })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: '导出明细' }))
    await waitFor(() => expect(exportExcel).toHaveBeenCalledExactlyOnceWith('2026-0006'))
    expect(downloadProcessReport).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /审核过程报告/ })).toBeNull()
  })

  it('disables the Excel button during export and lets a failed export be retried', async () => {
    let reject!: (error: Error) => void
    exportExcel.mockReturnValueOnce(new Promise((_resolve, rejectNext) => { reject = rejectNext }))
    mountTask(); await ready()
    fireEvent.click(screen.getByRole('button', { name: '导出明细' }))
    expect((screen.getByRole('button', { name: '导出中…' }) as HTMLButtonElement).disabled).toBe(true)
    // Ant Design's message handle is thenable. The exporter catch returns it,
    // so its finally runs after the toast closes; advance that UI timer only.
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      await act(async () => reject(new Error('isolated export failed')))
      expect(screen.getByText('isolated export failed')).toBeTruthy()
      await act(async () => { await vi.advanceTimersByTimeAsync(3500) })
    } finally { vi.useRealTimers() }
    fireEvent.click(screen.getByRole('button', { name: '导出明细' }))
    await waitFor(() => expect(exportExcel).toHaveBeenCalledTimes(2))
  })

  it('can export current materials without any previous review run', async () => {
    businessReview.mockResolvedValue({ status: 'not_run', is_current: false, findings: [] })
    mountTask(); await ready()
    fireEvent.click(screen.getByRole('button', { name: '导出明细' }))
    await waitFor(() => expect(exportExcel).toHaveBeenCalledExactlyOnceWith('2026-0006'))
    expect(downloadProcessReport).not.toHaveBeenCalled()
  })

  it('switches both controlled tabs and keeps the mail in the review panel', async () => {
    mountTask(); await ready()
    for (const key of ['parsing-evidence', 'review', 'parsing-evidence', 'review']) {
      act(() => tab(key).click()); expectActive(key)
    }
    expect(expectActive('review').querySelector('.review-mail-footer')).not.toBeNull()
    expect(await screen.findByRole('textbox', { name: '正式邮件正文' })).toBeTruthy()
  })

  it('keeps the selected parsing tab when the pending review arrives', async () => {
    let finishReview!: (value: typeof syntheticRun) => void
    businessReview.mockImplementation(() => new Promise(resolve => { finishReview = resolve }))
    mountTask(); await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    act(() => tab('parsing-evidence').click()); expectActive('parsing-evidence')
    await act(async () => finishReview(syntheticRun))
    expectActive('parsing-evidence')
    act(() => tab('review').click()); expectActive('review')
  })
})
