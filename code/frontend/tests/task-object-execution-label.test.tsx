import { App, ConfigProvider } from 'antd'
import { cleanup, render, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { BusinessReviewRun, ExecutionInfo, TaskDetail } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

// Isolated real page rendering: no network, commands, business data or AI.
const state = vi.hoisted(() => ({
  detail: null as TaskDetail | null,
  review: null as BusinessReviewRun | null,
  load: vi.fn().mockResolvedValue(undefined),
  reviewLoad: vi.fn().mockResolvedValue(undefined),
  httpGet: vi.fn(),
}))
vi.mock('@/api', () => ({ api: {}, apiErrorMessage: () => '离线测试', http: { get: state.httpGet } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (select: (s: unknown) => unknown) => select({ role: 'operator', displayName: '合成经办人' }) }))
vi.mock('@/supportingExport', () => ({ downloadSupportingMaterialsExcel: vi.fn() }))
vi.mock('@/views/task-object/hooks/useChecks', () => ({
  toRows: () => [], useChecks: () => ({ detail: state.detail, results: [], loading: false,
    loadError: false, resultsError: false, acting: false, attachableDocs: [],
    load: state.load, refreshResults: state.load, setDetail: vi.fn(), downloadDoc: vi.fn(), doComplete: vi.fn() }),
}))
vi.mock('@/views/task-object/hooks/useBusinessReview', () => ({ useBusinessReview: () => ({
  review: state.review, loading: false, error: false, load: state.reviewLoad, applyReview: vi.fn(), progressError: false,
}) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/hooks/usePdfLocator', () => ({ usePdfLocator: () => ({
  pdfVisible: false, pdfSource: null, pdfMode: 'locate', pdfDocuments: [], close: vi.fn(),
  viewDoc: vi.fn(), browseDocument: vi.fn(), selectDocument: vi.fn(), locateRow: vi.fn(),
}) }))
vi.mock('@/views/task-object/hooks/useSupplement', () => ({ useSupplement: () => ({
  supping: false, suppNote: '', setSuppNote: vi.fn(), suppDocuments: [], setSuppDocuments: vi.fn(),
  parsing: false, inputDigest: '', fieldVal: (_d: string, _k: string, v: unknown) => String(v ?? ''),
  setField: vi.fn(), doSupplement: vi.fn(),
}) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ entries: [] }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/PaymentReviewSummary', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null, materialDisplayName: () => '合成材料' }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))

import TaskObjectView from '@/views/TaskObjectView'

function execution(status: ExecutionInfo['status']): ExecutionInfo {
  return { id: 'synthetic-execution', job_id: 1, stage: 'review', status, attempts: 1, retryable: false }
}
function setSnapshot(status: TaskDetail['status'], runStatus: ExecutionInfo['status'], technicalFailure = false) {
  state.detail = { id: 1, task_code: 'SYNTHETIC-LABEL', status, customer_name: '合成客户',
    documents: [], result_counts: {} } as unknown as TaskDetail
  state.review = { run_id: 1, task_code: state.detail.task_code, status: 'needs_review', is_current: true,
    findings: [technicalFailure ? { ...syntheticFinding('needs_review'),
      c1_review: { status: 'needs_review', service_error: 'invalid_sdk_item' } } : syntheticFinding('needs_review')],
    execution: execution(runStatus), decision_model: { status: 'completed', threshold: .9 }, advisories: {} }
}
async function renderLabel() {
  const result = render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <TaskObjectView taskCode="SYNTHETIC-LABEL" />
    </MemoryRouter>
  </App></ConfigProvider>)
  await waitFor(() => expect(state.httpGet).toHaveBeenCalled())
  const tag = result.container.querySelector('.title-row .ant-tag')
  expect(tag).not.toBeNull()
  return tag!.textContent
}
afterEach(cleanup)
beforeEach(() => {
  vi.clearAllMocks()
  state.load.mockResolvedValue(undefined)
  state.reviewLoad.mockResolvedValue(undefined)
  state.httpGet.mockResolvedValue({ data: { task_code: 'SYNTHETIC-LABEL', required: false,
    confirmed: false, status: 'not_required', groups: [], materials: [], events: [] } })
})

describe('task heading distinguishes the actual execution from the business workflow stage', () => {
  it('shows incomplete checks after completed execution without claiming it is still running', async () => {
    setSnapshot('ai_reviewing', 'completed', true)
    expect(await renderLabel()).toBe('审核已结束，部分检查未完成')
  })
  it('shows ended and pending handling for real business doubts, without implying approval', async () => {
    setSnapshot('ai_reviewing', 'completed')
    expect(await renderLabel()).toBe('审核已结束，待处理')
  })
  it('does not call a completed execution with a failed business rule approved', async () => {
    setSnapshot('ai_reviewing', 'completed')
    state.review!.findings = [syntheticFinding('fail')]
    expect(await renderLabel()).toBe('审核已结束，待处理')
  })
  it.each(['queued', 'running'] as const)('keeps active %s execution in the running stage', async status => {
    setSnapshot('ai_reviewing', status, true)
    expect(await renderLabel()).toBe('智能审核中')
  })
  it.each([['failed', '审核未完成'], ['interrupted', '审核已中断']] as const)('keeps %s execution wording', async (status, label) => {
    setSnapshot('ai_reviewing', status)
    expect(await renderLabel()).toBe(label)
  })
  it.each([['to_recheck', '待复核'], ['completed', '已完成']] as const)('does not overwrite business stage %s', async (status, label) => {
    setSnapshot(status, 'completed', true)
    expect(await renderLabel()).toBe(label)
  })
  it('does not label a stale finding as a failure of the latest completed input', async () => {
    setSnapshot('ai_reviewing', 'completed', true)
    state.review!.is_current = false
    expect(await renderLabel()).toBe('审核已结束，待处理')
  })
  it('keeps the workflow label if there is no execution receipt', async () => {
    setSnapshot('ai_reviewing', 'completed')
    state.review!.execution = null
    expect(await renderLabel()).toBe('智能审核中')
  })
})
