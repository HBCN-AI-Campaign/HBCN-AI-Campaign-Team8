import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { BusinessReviewRun, ExecutionInfo, TaskDetail } from '@/types'
import { syntheticRun } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  executionProgress: vi.fn(), runBusinessReview: vi.fn() }))
vi.mock('@/api', () => ({ api, http: { get: async () => ({ data: {
  task_code: 'SYNTHETIC', required: false, confirmed: true, groups: [], materials: [], events: [],
} }) }, apiErrorMessage: (_: unknown, fallback: string) => fallback }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (select: (s: unknown) => unknown) => select({ role: 'operator' }) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ entries: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/PaymentReviewSummary', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null, materialDisplayName: () => '隔离材料' }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
import TaskObjectView from '@/views/TaskObjectView'

const submittedWarning = '审核已提交，任务详情暂未刷新；请以执行进度为准，勿重复提交。'
function deferred<T>() {
  let resolve!: (value: T) => void
  return { promise: new Promise<T>(yes => { resolve = yes }), resolve: (value: T) => resolve(value) }
}
function execution(status: ExecutionInfo['status']): ExecutionInfo {
  return { id: 'isolated-review', job_id: 1, stage: 'review', status, attempts: 1, retryable: false }
}
function review(active = false): BusinessReviewRun {
  return { ...syntheticRun, findings: [], execution: active ? execution('queued') : null }
}
function detail(active = false): TaskDetail {
  return { id: 1, task_code: 'SYNTHETIC', borrower: '重审回执隔离客户', documents: [], result_counts: {},
    status: active ? 'ai_reviewing' : 'pending', execution: active ? execution('queued') : null } as TaskDetail
}
function page() {
  return <ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <TaskObjectView taskCode="SYNTHETIC" />
    </MemoryRouter>
  </App></ConfigProvider>
}
async function start(mode: 'affected' | 'all' = 'affected') {
  await screen.findByText('重审回执隔离客户')
  const button = (await screen.findByText(mode === 'affected' ? '重审受影响项' : '全部重新审核')).closest('button')!
  await waitFor(() => expect(button.disabled).toBe(false))
  fireEvent.click(button)
  await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledOnce())
}

beforeEach(() => {
  vi.resetAllMocks()
  api.taskDetail.mockResolvedValue(detail(true)).mockResolvedValueOnce(detail())
  api.getResults.mockResolvedValue([])
  api.businessReview.mockResolvedValue(review())
  api.runBusinessReview.mockResolvedValue(review(true))
  api.executionProgress.mockReturnValue(new Promise(() => {}))
})

describe('页头重审受理回执与附带读取反馈（真实TaskView/hooks，隔离API）', () => {
  it('已受理后旧结果读取失败仍保留进度，最终按服务端完成回执读取新run', async () => {
    const progress = deferred<ExecutionInfo>()
    let finalReady = false
    api.businessReview.mockResolvedValueOnce(review()).mockImplementation(async () => {
      if (!finalReady) throw new Error('isolated extra review read unavailable')
      return { ...review(), run_id: 46, execution: execution('completed') }
    })
    api.executionProgress.mockReturnValue(progress.promise)
    render(page())
    await screen.findByText('重审回执隔离客户')
    api.getResults.mockRejectedValueOnce(new Error('isolated results read failed'))
    await start()
    await waitFor(() => expect(screen.queryByText(submittedWarning)
      ?? screen.queryByText(/审核响应未确认/)).not.toBeNull(), { timeout: 10000 })
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    expect(screen.getByText(submittedWarning)).toBeTruthy()
    expect(screen.queryByText(/审核响应未确认/)).toBeNull()
    expect(screen.queryByText(/审核请求未正常返回/)).toBeNull()
    await waitFor(() => expect(api.executionProgress).toHaveBeenCalled(), { timeout: 10000 })
    finalReady = true
    await act(async () => progress.resolve(execution('completed')))
    await screen.findByText('审核已结束，待处理', {}, { timeout: 10000 })
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.runBusinessReview).toHaveBeenCalledExactlyOnceWith('SYNTHETIC', undefined, undefined, { review_mode: 'affected' })
  }, 120000)

  it('POST本身未确认仍只读恢复真实排队状态，不伪报已确认成功或再次提交', async () => {
    api.runBusinessReview.mockRejectedValueOnce(new Error('isolated response lost'))
    api.businessReview.mockResolvedValueOnce(review()).mockResolvedValue(review(true))
    render(page())
    await start('all')
    await screen.findByText('审核请求未正常返回，已读取服务端状态；请以执行进度为准，勿重复提交。', {}, { timeout: 10000 })
    expect(api.businessReview).toHaveBeenCalledTimes(2)
    expect(api.runBusinessReview).toHaveBeenCalledExactlyOnceWith('SYNTHETIC', undefined, undefined, { review_mode: 'all' })
    expect(screen.queryByText('已提交审核，请查看执行进度')).toBeNull()
    expect(screen.queryByText(submittedWarning)).toBeNull()
  }, 120000)

  it('POST与附带读取均成功时沿原流程，不做未确认恢复GET', async () => {
    render(page())
    await start()
    await waitFor(() => expect(api.taskDetail).toHaveBeenCalledTimes(2))
    await waitFor(() => expect(api.getResults).toHaveBeenCalledTimes(2))
    expect(api.businessReview).toHaveBeenCalledTimes(1)
    expect(screen.queryByText(submittedWarning)).toBeNull()
    expect(screen.queryByText(/审核响应未确认/)).toBeNull()
    expect(api.runBusinessReview).toHaveBeenCalledOnce()
  }, 120000)
})
