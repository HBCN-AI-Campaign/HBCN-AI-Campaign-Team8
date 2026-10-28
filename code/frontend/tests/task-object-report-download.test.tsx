import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { StrictMode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { oldRuleResults, syntheticRun } from './fixtures/synthetic-review'

const { downloadProcessReport, businessReview, taskDetail, getResults } = vi.hoisted(() => ({
  downloadProcessReport: vi.fn(),
  businessReview: vi.fn(),
  taskDetail: vi.fn(),
  getResults: vi.fn(),
}))

vi.mock('@/api', () => ({
  api: {
    businessReview,
    taskDetail,
    getResults,
    downloadBusinessReviewProcessReport: downloadProcessReport,
  },
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: (selector: (state: { role: string; displayName: string }) => unknown) =>
    selector({ role: 'reviewer', displayName: '测试审核员' }),
}))

vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
const panelSnapshot = vi.hoisted(() => ({ changed: null as null | ((run: typeof syntheticRun) => void) }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: (props: { onReviewChanged: (run: typeof syntheticRun) => void }) => {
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
  expect(panel?.classList.contains('ant-tabs-tabpane-active')).toBe(true)
  expect(panel?.getAttribute('aria-hidden')).not.toBe('true')
  return panel!
}

describe('TaskObjectView report download', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    taskDetail.mockResolvedValue({
      id: 6, task_code: '2026-0006', status: 'to_recheck', borrower: '测试客户',
      customer_name: '测试客户', customer_no: 'C-0006', drawdown_currency: 'CNY',
      drawdown_amount: '100', documents: [], result_counts: {},
    })
    getResults.mockResolvedValue([])
    businessReview.mockResolvedValue({
      is_current: true,
      findings: [],
    })
    downloadProcessReport.mockResolvedValue({ text: async () => '<html><body>report</body></html>' } as Blob)
    Object.defineProperty(URL, 'createObjectURL', {
      configurable: true,
      value: vi.fn(() => 'blob:test-report'),
    })
    Object.defineProperty(URL, 'revokeObjectURL', {
      configurable: true,
      value: vi.fn(),
    })
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
  })

  it('补件链接直接进入最终回复页，不要求用户手动寻找补件入口', async () => {
    mountTask('/tasks/2026-0006?tab=final')
    await waitFor(() => expectActive('final'))
  })

  it('顶部、最终提示和草稿使用当前持久审核，原规则仍明确保留 (isolated synthetic)', async () => {
    businessReview.mockResolvedValue({ ...syntheticRun, task_code: '2026-0006' })
    getResults.mockResolvedValue(oldRuleResults)
    const view = mountTask()
    await waitFor(() => expect(view.container.querySelector('.hdr-redline')?.textContent)
      .toContain('4 项通过 · 3 项不通过 · 2 项不适用 · 31 项待核实'))
    expect(view.container.querySelector('.hdr-redline')?.textContent).not.toContain('7 项')
    expect(screen.getByText(/原规则结果（包含单份材料与专项检查/)).toBeTruthy()
    fireEvent.click(tab('final'))
    expect(await screen.findByText(/当前审核存在 3 项不通过，31 项待核实/)).toBeTruthy()
    await waitFor(() => expect((screen.getByLabelText('邮件正文') as HTMLTextAreaElement).value).toContain('当前理由 fail-0'))
    expect((screen.getByLabelText('邮件正文') as HTMLTextAreaElement).value).not.toContain('旧字段缺失')
    expect(screen.queryByText(/存在 7 项不通过/)).toBeNull()
  })

  it('does not let an earlier parent GET replace a newer panel snapshot', async () => {
    const pending: ((run: typeof syntheticRun) => void)[] = []
    businessReview.mockImplementation(() => new Promise(resolve => pending.push(resolve)))
    const view = mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    await waitFor(() => expect(pending.length).toBeGreaterThan(0))
    const newer = { ...syntheticRun, run_id: 46, task_code: '2026-0006', findings: [syntheticRun.findings[0]] }
    act(() => panelSnapshot.changed!(newer))
    expect(view.container.querySelector('.hdr-redline')?.textContent).toContain('1 项通过 · 0 项不通过')
    await act(async () => { pending.forEach(resolve => resolve({ ...syntheticRun, task_code: '2026-0006' })) })
    expect(view.container.querySelector('.hdr-redline')?.textContent).toContain('1 项通过 · 0 项不通过')
  })
  it('calls the process-report API from the enabled final-tab button', async () => {
    mountTask()

    await waitFor(() => expect(businessReview).toHaveBeenCalledWith('2026-0006'))
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('final'))

    const button = [...document.querySelectorAll<HTMLButtonElement>('.ant-tabs-tabpane-active button')]
      .find((candidate) => candidate.textContent?.includes('下载审核过程报告（含未决项）'))
    expect(button).toBeDefined()
    expect(button?.disabled).toBe(false)
    fireEvent.click(button!)

    await waitFor(() => expect(downloadProcessReport).toHaveBeenCalledWith('2026-0006'))
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()
  })

  it('未核实或旧版结果不禁用含未决过程报告入口', async () => {
    businessReview.mockResolvedValue({ is_current: false, findings: [], decision_model: { status: 'pending' } })
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('final'))
    const buttons = [...document.querySelectorAll<HTMLButtonElement>('.ant-tabs-tabpane-active button')]
      .filter(button => button.textContent?.includes('审核过程报告（含未决项）'))
    expect(buttons).toHaveLength(2)
    expect(buttons.every(button => !button.disabled)).toBe(true)
    fireEvent.click(buttons.find(button => button.textContent?.includes('下载'))!)
    await waitFor(() => expect(downloadProcessReport).toHaveBeenCalledWith('2026-0006'))
  })

  it('previews the process report in a sandboxed dialog and releases its blob on close', async () => {
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('final'))

    const button = screen.getByRole('button', { name: /查看审核过程报告（含未决项）/ })
    fireEvent.click(button)

    await waitFor(() => expect(downloadProcessReport).toHaveBeenCalledWith('2026-0006'))
    const dialog = await screen.findByRole('dialog')
    const frame = dialog.querySelector<HTMLIFrameElement>('iframe[title="审核过程报告预览"]')
    expect(frame).not.toBeNull()
    expect(frame?.getAttribute('sandbox')).toBe('')
    expect(dialog.contains(screen.getByText('审核过程报告（含未决项）'))).toBe(true)

    fireEvent.click(dialog.querySelector<HTMLButtonElement>('.ant-modal-close')!)
    await waitFor(() => expect(document.querySelector('iframe[title="审核过程报告预览"]')).toBeNull())
  })

  it('shows a visible error when process report preview fails', async () => {
    downloadProcessReport.mockRejectedValueOnce(new Error('network'))
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('final'))
    fireEvent.click(screen.getByRole('button', { name: /查看审核过程报告（含未决项）/ }))

    const error = await screen.findByText('审核过程报告暂时无法查看，请稍后重试或下载报告文件。')
    expect((await screen.findByRole('dialog')).contains(error)).toBe(true)
  })

  it('switches all three controlled tabs and their panels with native DOM clicks', async () => {
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    expectActive('review')

    for (const key of ['parsing-evidence', 'review', 'final', 'review', 'parsing-evidence', 'final']) {
      act(() => tab(key).click())
      await waitFor(() => expectActive(key))
    }
    expect(expectActive('final').textContent).toContain('下载审核过程报告（含未决项）')
    expect(downloadProcessReport).not.toHaveBeenCalled()
  })

  it('keeps the chosen tab when the pending review snapshot arrives', async () => {
    let finishReview!: (value: { is_current: boolean; findings: never[] }) => void
    businessReview.mockImplementation(() => new Promise(resolve => { finishReview = resolve }))
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    act(() => tab('final').click())
    expectActive('final')

    await act(async () => { finishReview({ is_current: true, findings: [] }) })
    expectActive('final')
    const button = expectActive('final').querySelector<HTMLButtonElement>('button')
    expect(button?.disabled).toBe(false)
    act(() => tab('parsing-evidence').click())
    expectActive('parsing-evidence')
  })
})
