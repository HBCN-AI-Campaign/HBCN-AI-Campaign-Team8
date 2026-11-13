import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { CheckResult, DocumentOut, FieldSource, TaskDetail } from '@/types'
import { syntheticRun } from './fixtures/synthetic-review'

const api = vi.hoisted(() => ({ taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  updateDocFields: vi.fn(), verifyDocumentFields: vi.fn(), refreshParsing: vi.fn() }))
vi.mock('@/api', async original => ({ ...await original<typeof import('@/api')>(), api,
  http: { get: async () => ({ data: { task_code: 'C09', required: false, confirmed: true,
    groups: [], materials: [], events: [] } }) },
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: Object.assign(
  (select: (s: { role: string }) => unknown) => select({ role: 'operator' }),
  { getState: () => ({ role: 'operator', token: 'isolated-token' }) },
) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ terms: [], matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/SubmitReviewAction', () => ({ default: () => null }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/business-review/SupplementDocuments', () => ({ default: () => null }))
// Keep actual TaskView, Panels, rule tables and usePdfLocator. The PDF rendering
// boundary exposes the real browse-selected source and actual sidePanel props;
// it neither manufactures a selected document nor supplies writing callbacks.
vi.mock('@/components/PdfSourceViewer', () => ({ default: (props: { visible: boolean;
  source: FieldSource | null; sidePanel?: ReactNode; onClose: () => void; onDownload?: () => void }) =>
  props.visible ? <section aria-label="C09原件渲染隔离壳">
    <output aria-label="当前浏览原件">{props.source?.doc_code}:{props.source?.pdf_file}</output>
    <aside aria-label="原文识别值与候选">{props.sidePanel}</aside>
    {props.onDownload && <button onClick={props.onDownload}>下载原件</button>}
    <button onClick={props.onClose}>关闭原件</button>
  </section> : null }))
// Only Modal portal/animation is replaced. Its real TaskView details children
// (including rule table and edit controls) remain mounted for assertions.
vi.mock('antd', async original => {
  const actual = await original<typeof import('antd')>()
  const Modal = (props: { open?: boolean; title?: ReactNode; children?: ReactNode }) => props.open
    ? <div role="dialog" aria-label={typeof props.title === 'string' ? props.title : undefined}>{props.children}</div> : null
  return { ...actual, Modal, default: { ...actual.default, ...actual, Modal } }
})

import TaskObjectView from '@/views/TaskObjectView'

const field = 'C09_AMOUNT'
const label = '归档材料金额'
const pdf = 'uploads/isolated/c09-current.pdf'
function material(): DocumentOut {
  const parsedFields = { [field]: { machine: { key: field, label, value: '100', kind: 'text', confidence: 0 } } }
  return { id: 91, doc_code: 'FACILITY_LETTER-01', type_code: 'FACILITY_LETTER', pdf_file: pdf,
    fields: { [field]: '100', _parsing: { fields: parsedFields },
      _parsing_current: { fields: parsedFields, field_resolution: { errors: [{ code: 'ISOLATED_FIELD_FAILURE' }] } } },
    field_sources: {}, field_decisions: { [field]: { working_value: '100', verification_status: 'needs_review' } } }
}
function detail(status: TaskDetail['status'] = 'completed'): TaskDetail {
  return { id: 91, task_code: 'C09', borrower: '归档字段能力隔离客户', submitted_by: 1,
    status, documents: [material()], result_counts: {} } as TaskDetail
}
const rule: CheckResult = { rule_id: 'C09-comparison', rule_name: '归档字段对照', rule_no: 1, sub_no: 1,
  rule_no_name: '归档字段对照', dimension: 'A', status: 'pass', why: '隔离对照值', suggestion: '',
  detail: [['归档规则金额', '100', '', { doc_id: 91, doc_code: 'FACILITY_LETTER-01', field_key: field,
    pdf_file: pdf, page: 1, bbox: [0.1, 0.1, 0.3, 0.3] }]] }
function mount(status: TaskDetail['status'] = 'completed') {
  api.taskDetail.mockResolvedValue(detail(status))
  return render(<ConfigProvider theme={{ token: { motion: false } }}><App>
    <MemoryRouter initialEntries={['/tasks/C09?tab=parsing-evidence']}
      future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><TaskObjectView taskCode="C09" /></MemoryRouter>
  </App></ConfigProvider>)
}
async function ready() {
  await screen.findByRole('button', { name: `${label} 展开` }, { timeout: 10000 })
  await waitFor(() => expect(document.querySelector('[aria-busy="true"]')).toBeNull(), { timeout: 10000 })
}
function noWrites() {
  expect(api.updateDocFields).not.toHaveBeenCalled()
  expect(api.verifyDocumentFields).not.toHaveBeenCalled()
  expect(api.refreshParsing).not.toHaveBeenCalled()
}
async function openRuleDetails() {
  fireEvent.click(screen.getByRole('tab', { name: /智能审核/ }))
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  const dialog = await screen.findByRole('dialog', { name: '审核明细' })
  fireEvent.click(await within(dialog).findByText('归档字段对照'))
  await within(dialog).findByText('归档规则金额')
  return dialog
}
beforeEach(() => {
  vi.clearAllMocks()
  api.getResults.mockResolvedValue([structuredClone(rule)])
  api.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'C09', findings: [] })
})

describe('归档任务的字段能力（真实TaskView装配、离线API）', () => {
  it('已归档中央字段只读且技术失败只保留诊断，不再邀请重识别或规则更正', async () => {
    mount()
    await ready()
    fireEvent.click(screen.getByRole('button', { name: `${label} 展开` }))
    expect(screen.getByText('字段识别存在技术失败')).toBeTruthy()
    expect(screen.getByRole('button', { name: '刷新状态' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '浏览整份原件' })).toBeTruthy()
    expect(screen.queryByRole('textbox', { name: `${label} 当前值` })).toBeNull()
    expect(screen.queryByRole('button', { name: /^确\s*认$/ })).toBeNull()
    expect(screen.queryByRole('button', { name: '重新识别并继续审核' })).toBeNull()
    expect(screen.queryByText('待保存')).toBeNull()
    const dialog = await openRuleDetails()
    expect(within(dialog).getByText('归档规则金额')).toBeTruthy()
    expect(dialog.querySelector('.rule-edit-btn')).toBeNull()
    noWrites()
  }, 180000)

  it('已归档同PDF从真实浏览入口打开侧栏，只读字段且保留原件下载入口', async () => {
    mount()
    await ready()
    fireEvent.click(screen.getByRole('button', { name: '浏览整份原件' }))
    const viewer = await screen.findByRole('region', { name: 'C09原件渲染隔离壳' })
    expect(within(viewer).getByLabelText('当前浏览原件').textContent).toBe(`FACILITY_LETTER-01:${pdf}`)
    const side = within(viewer).getByRole('complementary', { name: '原文识别值与候选' })
    fireEvent.click(within(side).getByRole('button', { name: `${label} 展开` }))
    expect(within(side).queryByText(/不对应当前材料/)).toBeNull()
    expect(within(side).getAllByText('100').length).toBeGreaterThan(0)
    expect(within(side).queryByRole('textbox', { name: `${label} 当前值` })).toBeNull()
    expect(within(side).queryByRole('button', { name: /^确\s*认$/ })).toBeNull()
    expect(within(viewer).getByRole('button', { name: '下载原件' })).toBeTruthy()
    noWrites()
  }, 180000)

  it('普通未归档任务仍可更正核实，技术失败重识别及规则更正能力保持', async () => {
    mount('pending')
    await ready()
    expect(screen.getByRole('button', { name: '重新识别并继续审核' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: `${label} 展开` }))
    const fresh = detail('pending')
    fresh.documents[0].fields[field] = '200'
    fresh.documents[0].field_decisions![field].working_value = '200'
    api.updateDocFields.mockResolvedValue(fresh)
    api.verifyDocumentFields.mockResolvedValue(fresh)
    fireEvent.change(screen.getByRole('textbox', { name: `${label} 当前值` }), { target: { value: '200' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    await waitFor(() => expect(api.updateDocFields).toHaveBeenCalledExactlyOnceWith('C09', 91, [{ field_key: field, value: '200' }]))
    await waitFor(() => expect(api.verifyDocumentFields).toHaveBeenCalledExactlyOnceWith('C09', 91, [{
      field_key: field, status: 'confirmed', basis_note: '人工核实当前工作值', source_ref: '',
    }]))
    const dialog = await openRuleDetails()
    expect(dialog.querySelector('.rule-edit-btn')).not.toBeNull()
    expect(api.refreshParsing).not.toHaveBeenCalled()
  }, 180000)
})
