import type { ReactNode } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import type { BusinessReviewRun, ExecutionInfo, TaskDetail } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  executionProgress: vi.fn(), runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(), api,
  http: { get: async () => ({ data: { task_code: 'FE07', required: false, confirmed: true,
    groups: [], materials: [], events: [] } }) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: Object.assign(
  (select: (s: { role: string }) => unknown) => select({ role: 'operator' }),
  { getState: () => ({ role: 'operator', token: 'isolated-token' }) },
) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ terms: [], matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null, materialDisplayName: () => '隔离材料' }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
// Preserve real Panel/Collapse/Card and TaskView hooks. Stub only Modal's jsdom
// lifecycle, retaining mounted children after the first opening like the product.
vi.mock('antd', async original => {
  const actual = await original<typeof import('antd')>()
  const React = await import('react')
  const Modal = ({ open, title, children }: { open?: boolean; title?: ReactNode; children?: ReactNode }) => {
    const shown = React.useRef(false)
    if (open) shown.current = true
    return shown.current ? <div role="dialog" aria-label={typeof title === 'string' ? title : undefined} hidden={!open}>{children}</div> : null
  }
  return { ...actual, Modal, default: { ...actual.default, ...actual, Modal } }
})
import TaskObjectView from '@/views/TaskObjectView'
import Panel from '@/views/task-object/BusinessReviewPanel'

const oldReason = '只针对旧审核A依据的理由R1'
const newReason = '用户核对新审核B后明确填写R2'
const notes = { ONE: '独立受控补充信息，不随处置清理' }
const execution = (status: ExecutionInfo['status']): ExecutionInfo => ({ id: 'isolated-FE07-job',
  job_id: 7, stage: 'review', status, attempts: 1, retryable: false })
function run(id = 31): BusinessReviewRun {
  return { run_id: id, task_code: 'FE07', is_current: true, status: 'needs_review', advisories: {},
    decision_model: { status: 'completed', threshold: .9 },
    findings: [{ ...syntheticFinding('needs_review', 'ONE'), risk_level: 'medium',
      rule_name: '独立业务审核项', why: id === 31 ? '旧审核A依据' : '新审核B依据',
      reason: id === 31 ? '旧审核A具体结论' : '新审核B具体结论' }] }
}
const wrap = (children: ReactNode) => <ConfigProvider theme={{ token: { motion: false } }}><App>{children}</App></ConfigProvider>
const changed = vi.fn()
function panel(review: BusinessReviewRun | null = run(), canReview = true) {
  return wrap(<Panel code="FE07" review={review} canReview={canReview} loading={false}
    supplementalNotes={notes} onRefresh={async () => review} onReviewChanged={changed} />)
}
const reasonInput = () => screen.getByPlaceholderText('处置理由（可空）') as HTMLTextAreaElement
const save = () => screen.getByRole('button', { name: /保存处置/ }) as HTMLButtonElement
function openReason(reason = oldReason) {
  fireEvent.click(screen.getByRole('button', { name: /确认已核实/ }))
  fireEvent.change(reasonInput(), { target: { value: reason } })
}
async function attemptInvalidSave() {
  expect.soft(save().disabled).toBe(true)
  fireEvent.click(save())
  await act(async () => {})
  expect.soft(api.resolveBusinessReview).not.toHaveBeenCalled()
}
beforeEach(() => {
  vi.resetAllMocks()
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  api.resolveBusinessReview.mockResolvedValue(run(32))
})

it('real TaskView fallback does not silently submit an old disposition against the new completed run', async () => {
  api.taskDetail.mockResolvedValue({ id: 7, task_code: 'FE07', borrower: '处置身份隔离客户',
    status: 'pending', documents: [], result_counts: {} } as TaskDetail)
  api.getResults.mockRejectedValue(new Error('isolated independent rule read failed'))
  api.businessReview.mockResolvedValueOnce(run()).mockResolvedValue({ ...run(32), execution: execution('completed') })
  api.runBusinessReview.mockResolvedValue({ ...run(), execution: execution('queued') })
  api.executionProgress.mockResolvedValue(execution('completed'))
  render(wrap(<MemoryRouter initialEntries={['/tasks/FE07?tab=review']}
    future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><TaskObjectView taskCode="FE07" /></MemoryRouter>))
  await screen.findByText('处置身份隔离客户')
  await screen.findByText('规则比对读取失败')
  fireEvent.click(await screen.findByRole('button', { name: '深度思考' }))
  const dialog = await screen.findByRole('dialog', { name: '审核明细' })
  // Medium-risk findings expand by default; do not toggle the already-open
  // real Collapse closed while adapting the earlier unclassified MD fixture.
  if (!within(dialog).queryByRole('button', { name: /确认已核实/ })) {
    fireEvent.click(await within(dialog).findByText('独立业务审核项'))
  }
  fireEvent.click(await within(dialog).findByRole('button', { name: /确认已核实/ }))
  fireEvent.change(reasonInput(), { target: { value: oldReason } })
  fireEvent.click(within(dialog).getByRole('button', { name: /重新审核本项/ }))
  await waitFor(() => expect(within(dialog).getByText('新审核B具体结论')).toBeTruthy(), { timeout: 15000 })
  expect(api.executionProgress).toHaveBeenCalled()
  expect(reasonInput().value).toBe(oldReason)
  const oldSaveWasEnabled = !save().disabled
  await attemptInvalidSave()
  if (oldSaveWasEnabled) {
    // Explicit before evidence: B is already rendered above, but the visible
    // old editor has really sent A's R1, not merely omitted an invalid label.
    expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('FE07', 'ONE', 'acknowledge', oldReason)
  }
  expect.soft(screen.queryByText(/审核版本或处置状态已更新/)).not.toBeNull()
  // A failed old implementation closes the submitted card; soft failures above
  // preserve the actual invalid POST evidence without cascading lookup failures.
  if (!screen.queryByPlaceholderText('处置理由（可空）')) return
  openReason(newReason)
  expect(save().disabled).toBe(false)
  fireEvent.click(save())
  await waitFor(() => expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('FE07', 'ONE', 'acknowledge', newReason))
  expect(api.runBusinessReview).toHaveBeenCalledExactlyOnceWith('FE07', undefined, ['ONE'])
}, 180000)

it('keeps a legitimate draft on same-run and temporary-null reads, but applies currentness and view permissions to an old editor', async () => {
  const mounted = render(panel())
  openReason()
  mounted.rerender(panel({ ...run() }))
  expect(reasonInput().value).toBe(oldReason)
  expect(save().disabled).toBe(false)
  mounted.rerender(panel(null))
  expect(screen.queryByPlaceholderText('处置理由（可空）')).toBeNull()
  mounted.rerender(panel(run()))
  expect(reasonInput().value).toBe(oldReason)
  expect(save().disabled).toBe(false)
  mounted.rerender(panel({ ...run(), is_current: false }))
  await attemptInvalidSave()
  if (!screen.queryByPlaceholderText('处置理由（可空）')) return
  mounted.rerender(panel(run(), false))
  await attemptInvalidSave()
  expect(reasonInput().value).toBe(oldReason)
  mounted.rerender(panel(run()))
  expect((screen.getByRole('textbox', { name: '补充本项信息' }) as HTMLTextAreaElement).value).toBe(notes.ONE)
})

it('requires an explicit current disposition opening after run/status or existing blocked eligibility changes', async () => {
  const mounted = render(panel())
  openReason()
  const latest = run(32)
  latest.findings[0].status = 'fail'
  latest.findings[0].resolution_blocked_reason = '当前依据存在独立阻断'
  mounted.rerender(panel(latest))
  await attemptInvalidSave()
  expect.soft(screen.queryByText(/审核版本或处置状态已更新/)).not.toBeNull()
  if (!screen.queryByPlaceholderText('处置理由（可空）')) return
  expect(reasonInput().value).toBe(oldReason)
  const available = run(32)
  available.findings[0].status = 'fail'
  mounted.rerender(panel(available))
  expect(save().disabled).toBe(true) // Unblocking does not migrate run-A draft.
  fireEvent.click(screen.getByRole('button', { name: /登记例外审批/ }))
  expect(reasonInput().value).toBe('')
  fireEvent.change(reasonInput(), { target: { value: newReason } })
  fireEvent.click(save())
  await waitFor(() => expect(api.resolveBusinessReview).toHaveBeenCalledExactlyOnceWith('FE07', 'ONE', 'approve_exception', newReason))
  expect(changed).toHaveBeenCalledTimes(1)
})
