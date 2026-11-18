import type { ReactNode } from 'react'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import type { BusinessReviewRun, DocumentOut, TaskDetail } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  runBusinessReview: vi.fn(), updateDocFields: vi.fn(), verifyDocumentFields: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(), api,
  http: { get: async () => ({ data: { task_code: 'FE09', required: false, confirmed: true,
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
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null, materialDisplayName: (doc: DocumentOut) => doc.doc_code }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
// Real field editor, review Panel, summary, Tabs and hooks are preserved. Only
// Modal's portal/animation lifecycle is isolated, with the real retained children.
vi.mock('antd', async original => {
  const actual = await original<typeof import('antd')>()
  const React = await import('react')
  const Modal = ({ open, title, children, onCancel }: { open?: boolean; title?: ReactNode;
    children?: ReactNode; onCancel?: () => void }) => {
    const shown = React.useRef(false)
    if (open) shown.current = true
    return shown.current ? <div role="dialog" aria-label={typeof title === 'string' ? title : undefined} hidden={!open}>
      <button onClick={onCancel}>关闭隔离明细</button>{children}
    </div> : null
  }
  return { ...actual, Modal, default: { ...actual.default, ...actual, Modal } }
})
import TaskObjectView from '@/views/TaskObjectView'

function doc(id: number): DocumentOut {
  const label = id === 10 ? '甲字段金额' : '乙字段金额'
  return { id, doc_code: id === 10 ? 'FACILITY_LETTER-A' : 'PAYMENT_INSTRUCTION-B',
    type_code: id === 10 ? 'FACILITY_LETTER' : 'PAYMENT_INSTRUCTION', pdf_file: `isolated-${id}.pdf`,
    fields: { amount: id === 10 ? '100' : '200', _parsing: { fields: { amount: { machine: {
      key: 'amount', label, value: id === 10 ? '100' : '200', kind: 'text', confidence: 0,
    } } } } }, field_sources: {},
    field_decisions: { amount: { working_value: id === 10 ? '100' : '200', verification_status: 'needs_review' } } }
}
const a = doc(10), b = doc(20)
function detail(documents = [a, b]): TaskDetail {
  return { id: 9, task_code: 'FE09', borrower: '选中刷新隔离客户', status: 'pending',
    submitted_by: 1, documents, result_counts: {} } as TaskDetail
}
function review(current = true): BusinessReviewRun {
  return { run_id: 91, task_code: 'FE09', is_current: current, status: 'needs_review', advisories: {},
    decision_model: { status: 'completed', threshold: .9 },
    findings: [10, 20].map(id => ({ ...syntheticFinding('needs_review', `F${id}`),
      risk_level: 'medium', rule_name: id === 10 ? '甲相关规则' : '乙相关规则',
      reason: id === 10 ? '甲历史字段依据' : '乙当前材料依据', related_fields: [{ doc_id: id, field_key: 'amount' }],
      evidence: [{ text: id === 10 ? '甲原引用保留' : '乙原引用保留', source: {
        doc_id: id, doc_code: id === 10 ? a.doc_code : b.doc_code, field_key: 'amount', pdf_file: `isolated-${id}.pdf`, page: 1,
      } }] })),
    review_summary: { schema: 'isolated', sections: [{ key: 'payment:20', technical_count: 0,
      status_counts: {}, items: [{ key: 'B', title: '乙摘要', reason: '乙支付全案要点', actions: [],
        finding_ids: ['F20'], status: 'needs_review', risk_level: 'medium' }] }] },
  }
}
function mount() {
  return render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/tasks/FE09?tab=parsing-evidence']}
      future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><TaskObjectView taskCode="FE09" /></MemoryRouter>
  </App></ConfigProvider>)
}
const parsing = () => fireEvent.click(screen.getByRole('tab', { name: /识别与证据/ }))
const reviewing = () => fireEvent.click(screen.getByRole('tab', { name: /智能审核/ }))
async function selectAField() {
  fireEvent.click(await screen.findByRole('button', { name: '甲字段金额 展开' }))
  const editor = screen.getByRole('textbox', { name: '甲字段金额 当前值' })
  const row = editor.closest('.field-row') ?? editor.closest('.field-row-body')
  expect(row).not.toBeNull()
  fireEvent.click(within(row as HTMLElement).getByRole('button', { name: '查看相关核对' }))
  const dialog = await screen.findByRole('dialog', { name: '审核明细' })
  expect(within(dialog).getByText('关联字段：甲字段金额')).toBeTruthy()
  fireEvent.click(within(dialog).getByRole('button', { name: '关闭隔离明细' }))
  parsing()
}
async function refresh() {
  fireEvent.click(screen.getByRole('button', { name: '刷新状态' }))
  await waitFor(() => expect(api.taskDetail).toHaveBeenCalledTimes(2))
  await waitFor(() => expect(screen.getByRole('button', { name: '刷新状态' }).className).not.toContain('loading'))
}
beforeEach(() => {
  vi.resetAllMocks()
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value: vi.fn() })
  api.taskDetail.mockResolvedValue(detail())
  api.getResults.mockResolvedValue([])
  api.businessReview.mockResolvedValue(review())
})

it('invalidates only a removed material selection after the real parsing refresh reads the other-tab latest collection', async () => {
  mount()
  await selectAField()
  api.taskDetail.mockResolvedValue(detail([b]))
  api.businessReview.mockResolvedValue(review(false))
  await refresh()
  expect(api.taskDetail).toHaveBeenLastCalledWith('FE09')
  expect.soft(screen.queryByRole('button', { name: '显示全部材料' })).toBeNull()
  expect.soft(screen.queryByRole('button', { name: '乙字段金额 展开' })).not.toBeNull()
  reviewing()
  expect(await screen.findByText('乙支付全案要点')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  const dialog = await screen.findByRole('dialog', { name: '审核明细' })
  expect.soft(within(dialog).queryByText('关联字段：甲字段金额')).toBeNull()
  expect.soft(within(dialog).queryByText('乙相关规则')).not.toBeNull()
  expect(screen.getByText(/以下为上次审核结果/)).toBeTruthy()
  expect(within(dialog).getByText('甲相关规则')).toBeTruthy() // History is retained, no auto-review replaces it.
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  expect(api.updateDocFields).not.toHaveBeenCalled()
  expect(api.verifyDocumentFields).not.toHaveBeenCalled()
}, 180000)

it('preserves the existing material and field selection on ordinary current-detail refresh and on detail read failure', async () => {
  mount()
  await selectAField()
  api.taskDetail.mockResolvedValue(detail([{ ...a, pdf_file: 'isolated-A-replacement.pdf' }, b]))
  await refresh()
  expect(screen.getByRole('button', { name: '显示全部材料' })).toBeTruthy()
  expect(await screen.findByRole('button', { name: '甲字段金额 展开' })).toBeTruthy()
  expect(screen.queryByRole('button', { name: '乙字段金额 展开' })).toBeNull()
  reviewing()
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  let dialog = await screen.findByRole('dialog', { name: '审核明细' })
  expect(within(dialog).getByText('关联字段：甲字段金额')).toBeTruthy()
  fireEvent.click(within(dialog).getByRole('button', { name: '关闭隔离明细' }))
  parsing()
  api.taskDetail.mockRejectedValue(new Error('isolated detail read failed'))
  fireEvent.click(screen.getByRole('button', { name: '刷新状态' }))
  await screen.findByText('任务详情暂不可用')
  expect(screen.getByRole('button', { name: '显示全部材料' })).toBeTruthy()
  reviewing()
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  dialog = await screen.findByRole('dialog', { name: '审核明细' })
  expect(within(dialog).getByText('关联字段：甲字段金额')).toBeTruthy()
  expect(api.runBusinessReview).not.toHaveBeenCalled()
}, 180000)

it('retains the reading tab, selected field DOM and scroll while a same-task refresh is pending and a new run arrives', async () => {
  mount()
  await selectAField()
  const field = screen.getByRole('button', { name: '甲字段金额 展开' })
  const readingTab = screen.getByRole('tab', { name: /识别与证据/ })
  const readingRegion = field.closest('[role="tabpanel"]') as HTMLElement
  readingRegion.scrollTop = 240
  let finishDetail!: (value: TaskDetail) => void
  let finishReview!: (value: BusinessReviewRun) => void
  api.taskDetail.mockReturnValue(new Promise<TaskDetail>(resolve => { finishDetail = resolve }))
  api.businessReview.mockReturnValue(new Promise<BusinessReviewRun>(resolve => { finishReview = resolve }))
  fireEvent.click(screen.getByRole('button', { name: '刷新状态' }))
  await waitFor(() => expect(api.businessReview).toHaveBeenCalledTimes(2))
  expect(readingTab.getAttribute('aria-selected')).toBe('true')
  expect(screen.getByRole('button', { name: '甲字段金额 展开' })).toBe(field)
  expect(readingRegion.scrollTop).toBe(240)
  await act(async () => {
    finishDetail(detail())
    finishReview({ ...review(), run_id: 92 })
  })
  expect(readingTab.getAttribute('aria-selected')).toBe('true')
  expect(screen.getByRole('button', { name: '甲字段金额 展开' })).toBe(field)
  expect(readingRegion.scrollTop).toBe(240)
  reviewing()
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  const dialog = await screen.findByRole('dialog', { name: '审核明细' })
  expect(within(dialog).getByText('关联字段：甲字段金额')).toBeTruthy()
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  expect(api.updateDocFields).not.toHaveBeenCalled()
  expect(api.verifyDocumentFields).not.toHaveBeenCalled()
}, 180000)
