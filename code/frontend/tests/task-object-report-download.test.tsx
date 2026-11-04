import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { StrictMode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { oldRuleResults, syntheticFinding, syntheticRun } from './fixtures/synthetic-review'
import serverVersions from './fixtures/review-version.synthetic.json'
import type { BusinessReviewVersion } from '../src/types'

const { downloadProcessReport, businessReview, taskDetail, getResults, refreshParsing } = vi.hoisted(() => ({
  downloadProcessReport: vi.fn(),
  businessReview: vi.fn(),
  taskDetail: vi.fn(),
  getResults: vi.fn(),
  refreshParsing: vi.fn(),
}))

vi.mock('@/api', async importOriginal => ({
  ...await importOriginal<typeof import('@/api')>(),
  api: {
    businessReview,
    taskDetail,
    getResults,
    refreshParsing,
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
  expect(panel, `selected tab: ${selected.outerHTML}`).not.toBeNull()
  expect(panel?.getAttribute('aria-labelledby')).toBe(selected.id)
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
      run_id: 1,
      status: 'needs_review',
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

  it.each(['recorded', 'legacy'] as const)('version binding: exports the backend %s DTO through the actual page', async kind => {
    const binding = serverVersions[kind] as BusinessReviewVersion
    const mailClicks: { connected: boolean; filename: string }[] = []
    vi.mocked(HTMLAnchorElement.prototype.click).mockImplementation(function (this: HTMLAnchorElement) {
      mailClicks.push({ connected: this.isConnected, filename: this.download })
    })
    businessReview.mockResolvedValue({ ...syntheticRun, task_code: serverVersions.task_code,
      run_id: binding.run_id, input_hash: binding.input_hash, review_version: binding,
      findings: [syntheticFinding('needs_review', 'version-binding')] })
    mountTask('/tasks/2026-0006?tab=final')
    await screen.findByText(`草稿依据：审核记录 #6；${kind === 'recorded' ? '已记录规则版本' : '规则版本未记录或无效'}`)
    await waitFor(() => expect((screen.getByLabelText('邮件正文') as HTMLTextAreaElement).value)
      .toContain('当前理由 version-binding'))
    fireEvent.click(screen.getByRole('button', { name: /下载邮件草稿 .eml/ }))
    expect(mailClicks).toContainEqual({ connected: true, filename: 'feedback-2026-0006.eml' })
    const blob = vi.mocked(URL.createObjectURL).mock.calls.at(-1)![0] as Blob
    const eml = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.onerror = () => reject(reader.error)
      reader.readAsText(blob)
    })
    expect(eml).toContain('X-Unsent: 1')
    expect(eml).toContain(`X-HBCN-Review-Run: ${binding.run_id}`)
    expect(eml).toContain(`X-HBCN-Review-Input-Hash: ${binding.input_hash}`)
    expect(eml).toContain(`X-HBCN-Review-Binding-Hash: ${binding.binding_hash}`)
    expect(eml).toContain(`X-HBCN-Review-Rule-Snapshot-Status: ${binding.rule_snapshot_status}`)
    expect(eml).toContain(`X-HBCN-Review-Rule-Snapshot-Hash: ${binding.rule_snapshot_hash ?? 'unknown'}`)
    expect(downloadProcessReport).not.toHaveBeenCalled()
  })

  it('补件链接直接进入最终回复页，不要求用户手动寻找补件入口', async () => {
    taskDetail.mockResolvedValue({
      id: 6, task_code: '2026-0006', status: 'need_supplement', borrower: '隔离补件客户',
      review_comment: '请补充已退回的材料', documents: [], result_counts: {},
    })
    businessReview.mockResolvedValue({
      ...syntheticRun, run_id: 5, task_code: '2026-0006',
      findings: [syntheticFinding('needs_review', 'pending-supplement')],
    })
    mountTask('/tasks/2026-0006?tab=final')
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    await waitFor(() => expect(expectActive('final').textContent).toContain('下载审核过程报告（含未决项）'))
    expect(screen.getByText('退回待补件')).toBeTruthy()
    expect(document.querySelector('.task-review-current-status')?.textContent).toContain('1 项待核实')
    expect((screen.getByRole('button', { name: /审核通过，归档/ }) as HTMLButtonElement).disabled).toBe(true)
    expect(downloadProcessReport).not.toHaveBeenCalled()
  })

  it('详情读取失败不渲染空任务，刷新后恢复', async () => {
    taskDetail.mockRejectedValue(new Error('isolated read unavailable'))
    mountTask('/tasks/2026-0006?tab=final')
    await screen.findByText('任务详情暂不可用')
    expect(screen.queryByText('客户待核实')).toBeNull()
    expect(screen.queryByRole('button', { name: /审核通过，归档/ })).toBeNull()
    taskDetail.mockResolvedValue({
      id: 6, task_code: '2026-0006', status: 'need_supplement', borrower: '读取恢复的客户',
      documents: [], result_counts: {},
    })
    fireEvent.click(screen.getByRole('button', { name: '刷新任务详情' }))
    await waitFor(() => expect(expectActive('final').textContent).toContain('下载审核过程报告（含未决项）'))
    expect(screen.getByText('退回待补件')).toBeTruthy()
    expect(screen.queryByText('任务详情暂不可用')).toBeNull()
  })

  it('规则结果读取失败保留材料和独立审核，只刷新失败结果', async () => {
    getResults.mockRejectedValue(new Error('isolated results timeout'))
    mountTask('/tasks/2026-0006?tab=final')
    await screen.findByText('原规则核对结果暂不可用，任务材料和业务审核仍可查看')
    expect(screen.queryByText('任务详情暂不可用')).toBeNull()
    expect(expectActive('final').textContent).toContain('下载审核过程报告（含未决项）')
    const detailReads = taskDetail.mock.calls.length
    const reviewReads = businessReview.mock.calls.length
    getResults.mockResolvedValue([])
    fireEvent.click(screen.getByRole('button', { name: '刷新核对结果' }))
    await waitFor(() => expect(screen.queryByText('原规则核对结果暂不可用，任务材料和业务审核仍可查看')).toBeNull())
    expect(taskDetail).toHaveBeenCalledTimes(detailReads)
    expect(businessReview).toHaveBeenCalledTimes(reviewReads)
  })

  it('统一后端状态：字段重识别queued只确认受理，不误判无结果为失败', async () => {
    const detail = { id: 6, task_code: '2026-0006', status: 'to_recheck', borrower: '隔离合成', documents: [], result_counts: {} }
    const snapshot = { is_current: false, findings: [], advisories: {}, decision_model: {
      status: 'partial', threshold: .9, field_resolution: { errors: [{ code: 'ISOLATED_PREVIOUS_ERROR' }] },
    } }
    businessReview.mockResolvedValue(snapshot)
    refreshParsing.mockImplementation(async () => {
      const execution = { id: 'a'.repeat(32), job_id: 1, stage: 'refresh', status: 'queued', attempts: 0, retryable: false }
      businessReview.mockResolvedValue({ ...snapshot, execution })
      return { status: 'queued', task: detail, task_code: detail.task_code, task_id: detail.id, changed: false, execution }
    })
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('parsing-evidence'))
    fireEvent.click(await screen.findByRole('button', { name: '重新识别字段' }))
    await screen.findByText('服务端执行状态：排队中')
    expect(refreshParsing).toHaveBeenCalledExactlyOnceWith('2026-0006', undefined)
    expect((screen.getByRole('button', { name: '重新识别字段' }) as HTMLButtonElement).disabled).toBe(true)
    expect(screen.queryByText(/未收到可确认的 AI 字段处理结果/)).toBeNull()
  })

  it('顶部、最终提示和草稿使用当前持久审核，原规则仍明确保留 (isolated synthetic)', async () => {
    businessReview.mockResolvedValue({ ...syntheticRun, task_code: '2026-0006' })
    getResults.mockResolvedValue(oldRuleResults)
    const view = mountTask()
    await waitFor(() => expect(view.container.querySelector('.task-review-current-status')?.textContent)
      .toContain('4 项通过 · 3 项不通过 · 2 项不适用 · 31 项待核实'))
    expect(view.container.querySelector('.task-review-current-status')?.textContent).not.toContain('7 项')
    expect(view.container.querySelector('.review-rule-count')?.textContent).toContain('显示')
    fireEvent.click(tab('final'))
    expect(await screen.findByText(/当前审核存在 3 项不通过，31 项待核实/)).toBeTruthy()
    await waitFor(() => expect((screen.getByLabelText('邮件正文') as HTMLTextAreaElement).value).toContain('当前理由 fail-0'))
    expect((screen.getByLabelText('邮件正文') as HTMLTextAreaElement).value).not.toContain('旧字段缺失')
    expect(screen.queryByText(/存在 7 项不通过/)).toBeNull()
  })

  it.each([
    { name: '原规则fail计数不阻挡当前结果', raw: oldRuleResults, findings: [syntheticFinding('pass')], current: true, disabled: false },
    { name: '原规则空表不另设门槛', raw: [], findings: [syntheticFinding('pass')], current: true, disabled: false },
    { name: '后端未要求处置不从fail再裁决', raw: oldRuleResults,
      findings: [{ ...syntheticFinding('fail'), requires_resolution: false }], current: true, disabled: false },
    { name: '硬边界原因仍阻挡', raw: [],
      findings: [{ ...syntheticFinding('pass'), completion_blocked_reason: '隔离硬边界原因' }], current: true, disabled: true },
    { name: '后端未处置项仍阻挡', raw: [], findings: [syntheticFinding('needs_review')], current: true, disabled: true },
    { name: '失效审核版本仍阻挡', raw: [], findings: [syntheticFinding('pass')], current: false, disabled: true },
    { name: '空审核结果不认定完成', raw: [], findings: [], current: true, disabled: true },
  ])('单轮减法：终审按钮遵循当前版本与后端原因：$name', async ({ raw, findings, current, disabled }) => {
    businessReview.mockResolvedValue({ ...syntheticRun, status: disabled ? 'needs_review' : 'ready_for_approval',
      is_current: current, findings })
    getResults.mockResolvedValue(raw)
    const view = mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    await waitFor(() => expect(view.container.querySelector('.task-review-current-status')?.textContent)
      .toContain(current && findings.length ? '当前审核：' : '尚无当前有效审核结论'))
    fireEvent.click(tab('final'))
    expect((screen.getByRole('button', { name: /审核通过，归档/ }) as HTMLButtonElement).disabled).toBe(disabled)
    if (findings.some(finding => finding.completion_blocked_reason)) {
      expect(screen.getByText(/当前审核仍有 1 项待处置/)).toBeTruthy()
    }
  })

  it('does not let an earlier parent GET replace a newer panel snapshot', async () => {
    const pending: ((run: typeof syntheticRun) => void)[] = []
    businessReview.mockImplementation(() => new Promise(resolve => pending.push(resolve)))
    const view = mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    await waitFor(() => expect(pending.length).toBeGreaterThan(0))
    fireEvent.click(screen.getByText(/审核结论、证据与处置/))
    await waitFor(() => expect(panelSnapshot.changed).toBeTypeOf('function'))
    const newer = { ...syntheticRun, run_id: 46, task_code: '2026-0006', findings: [syntheticRun.findings[0]] }
    act(() => panelSnapshot.changed!(newer))
    expect(view.container.querySelector('.task-review-current-status')?.textContent).toContain('1 项通过 · 0 项不通过')
    await act(async () => { pending.forEach(resolve => resolve({ ...syntheticRun, task_code: '2026-0006' })) })
    expect(view.container.querySelector('.task-review-current-status')?.textContent).toContain('1 项通过 · 0 项不通过')
  })
  it('calls the process-report API from the enabled final-tab button', async () => {
    mountTask()

    await waitFor(() => expect(businessReview).toHaveBeenCalledWith('2026-0006', { silent: false }))
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('final'))

    const button = [...document.querySelectorAll<HTMLButtonElement>('.ant-tabs-tabpane-active button')]
      .find((candidate) => candidate.textContent?.includes('下载审核过程报告（含未决项）'))
    expect(button).toBeDefined()
    expect(button?.disabled).toBe(false)
    fireEvent.click(button!)

    await waitFor(() => expect(downloadProcessReport).toHaveBeenCalledWith('2026-0006', { silent: true }))
    expect(URL.revokeObjectURL).not.toHaveBeenCalled()
  })

  it('未核实或旧版结果不禁用含未决过程报告入口', async () => {
    businessReview.mockResolvedValue({ run_id: 1, status: 'needs_review', is_current: false, findings: [], decision_model: { status: 'pending' } })
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('final'))
    const buttons = [...document.querySelectorAll<HTMLButtonElement>('.ant-tabs-tabpane-active button')]
      .filter(button => button.textContent?.includes('审核过程报告（含未决项）'))
    expect(buttons).toHaveLength(2)
    expect(buttons.every(button => !button.disabled)).toBe(true)
    fireEvent.click(buttons.find(button => button.textContent?.includes('下载'))!)
    await waitFor(() => expect(downloadProcessReport).toHaveBeenCalledWith('2026-0006', { silent: true }))
  })

  it('previews the process report in a sandboxed dialog and releases its blob on close', async () => {
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('final'))

    const button = screen.getByRole('button', { name: /查看审核过程报告（含未决项）/ })
    fireEvent.click(button)

    await waitFor(() => expect(downloadProcessReport).toHaveBeenCalledWith('2026-0006', { silent: true, signal: expect.any(AbortSignal) }))
    const dialog = await screen.findByRole('dialog')
    await waitFor(() => expect(dialog.querySelector('iframe')).not.toBeNull())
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

    const error = await screen.findByText('network')
    expect((await screen.findByRole('dialog')).contains(error)).toBe(true)
  })

  it('加载中可关闭取消，重新打开后旧请求迟到不能覆盖新报告', async () => {
    let finishOld!: (value: Blob) => void
    downloadProcessReport.mockReturnValueOnce(new Promise(resolve => { finishOld = resolve }))
    mountTask('/?tab=final')
    const button = await screen.findByRole('button', { name: /查看审核过程报告（含未决项）/ })
    fireEvent.click(button)
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('正在读取审核过程报告')
    const signal = downloadProcessReport.mock.calls[0][1].signal as AbortSignal
    fireEvent.click(dialog.querySelector<HTMLButtonElement>('.ant-modal-close')!)
    expect(signal.aborted).toBe(true)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    fireEvent.click(button)
    await waitFor(() => expect(document.querySelector('iframe')?.getAttribute('srcdoc')).toContain('report'))
    await act(async () => finishOld({ text: async () => 'OLD REPORT' } as Blob))
    expect(document.querySelector('iframe')?.getAttribute('srcdoc')).not.toContain('OLD REPORT')
    expect(downloadProcessReport).toHaveBeenCalledTimes(2)
  })

  it('离开页面中止预览，迟到下载不会弹出文件', async () => {
    let finishPreview!: (value: Blob) => void
    let finishDownload!: (value: Blob) => void
    downloadProcessReport.mockReturnValueOnce(new Promise(resolve => { finishPreview = resolve }))
      .mockReturnValueOnce(new Promise(resolve => { finishDownload = resolve }))
    const view = mountTask('/?tab=final')
    fireEvent.click(await screen.findByRole('button', { name: /查看审核过程报告（含未决项）/ }))
    const signal = downloadProcessReport.mock.calls[0][1].signal as AbortSignal
    fireEvent.click(screen.getByRole('button', { name: /下载审核过程报告（含未决项）/ }))
    view.unmount()
    expect(signal.aborted).toBe(true)
    await act(async () => {
      finishPreview({ text: async () => 'OLD REPORT' } as Blob)
      finishDownload(new Blob(['OLD DOWNLOAD']))
    })
    expect(URL.createObjectURL).not.toHaveBeenCalled()
    expect(HTMLAnchorElement.prototype.click).not.toHaveBeenCalled()
  })

  it('无审核批次时报告尚未生成，查看和下载均不发请求', async () => {
    businessReview.mockResolvedValue({ status: 'not_run', is_current: false, findings: [] })
    mountTask()
    await screen.findByText('审核过程报告尚未生成，请等待首轮审核结果。')
    expect(screen.queryByText(/可查看或下载含未决项的过程报告/)).toBeNull()
    fireEvent.click(tab('final'))
    for (const action of ['查看', '下载']) {
      const button = screen.getByRole('button', { name: new RegExp(`${action}审核过程报告（尚未生成）`) }) as HTMLButtonElement
      expect(button.disabled).toBe(true)
      fireEvent.click(button)
    }
    expect(downloadProcessReport).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it.each(['查看', '下载'])('%s遇到无审核记录409时解释等待审核，不误导刷新', async action => {
    const json = JSON.stringify({ detail: '尚无审核记录可导出过程报告' })
    // jsdom Blob lacks text(); preserve the browser Blob contract for the binary error response.
    const data = Object.assign(new Blob([json], { type: 'application/json' }), { text: async () => json })
    downloadProcessReport.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 409'), {
      isAxiosError: true, response: { status: 409, data },
    }))
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('final'))
    fireEvent.click(screen.getByRole('button', { name: new RegExp(`${action}审核过程报告（含未决项）`) }))
    await screen.findByText('审核过程报告尚未生成，请等待首轮审核结果。')
    expect(screen.queryByText(/请刷新状态后再操作/)).toBeNull()
  })

  it('报告请求遇到已归档409时保留最终报告指引', async () => {
    downloadProcessReport.mockRejectedValueOnce(Object.assign(new Error('Request failed with status code 409'), {
      isAxiosError: true, response: { status: 409, data: { detail: '已归档任务请下载最终审核报告' } },
    }))
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    fireEvent.click(tab('final'))
    fireEvent.click(screen.getByRole('button', { name: /查看审核过程报告（含未决项）/ }))
    await screen.findByText('已归档任务请下载最终审核报告')
    expect(screen.queryByText('审核过程报告尚未生成，请等待首轮审核结果。')).toBeNull()
  })

  it('switches all three controlled tabs and their panels with native DOM clicks', async () => {
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    expect(expectActive('review').querySelector('.tbo')).not.toBeNull()

    for (const key of ['parsing-evidence', 'review', 'final', 'review', 'parsing-evidence', 'final']) {
      act(() => tab(key).click())
      await waitFor(() => expectActive(key))
      expect(!!expectActive(key).querySelector('.tbo')).toBe(key === 'review')
    }
    expect(expectActive('final').textContent).toContain('下载审核过程报告（含未决项）')
    expect(downloadProcessReport).not.toHaveBeenCalled()
  })

  it('keeps the chosen tab when the pending review snapshot arrives', async () => {
    let finishReview!: (value: typeof syntheticRun) => void
    businessReview.mockImplementation(() => new Promise(resolve => { finishReview = resolve }))
    mountTask()
    await waitFor(() => expect(document.querySelector('.ant-card-loading')).toBeNull())
    act(() => tab('final').click())
    expectActive('final')
    const pendingButton = screen.getByRole('button', { name: /查看审核过程报告（待确认）/ }) as HTMLButtonElement
    expect(pendingButton.disabled).toBe(true)
    fireEvent.click(pendingButton)
    expect(downloadProcessReport).not.toHaveBeenCalled()

    await act(async () => { finishReview({ ...syntheticRun, findings: [] }) })
    expectActive('final')
    const button = screen.getByRole('button', { name: /查看审核过程报告（含未决项）/ }) as HTMLButtonElement
    expect(button.disabled).toBe(false)
    act(() => tab('parsing-evidence').click())
    expectActive('parsing-evidence')
  })
})
