import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { CheckResult, DocumentOut } from '@/types'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'

const { api, http } = vi.hoisted(() => ({
  api: { taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
    runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn(), refreshParsing: vi.fn() },
  http: { get: vi.fn(() => Promise.resolve({ data: {
    groups: [], materials: [], events: [], unassigned_document_ids: [],
    versions: [], current: null, current_review: { is_current: false }, can_edit: false,
  } })) },
}))
vi.mock('@/api', () => ({ api, http }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: unknown) => unknown) =>
  selector({ role: 'reviewer', displayName: 'Offline reviewer' }) }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ matchers: [] }) }))
import TaskObjectView from '@/views/TaskObjectView'

describe('review workbench navigation', () => {
  beforeEach(() => vi.clearAllMocks())
  it('does not render a duplicate task-items entry or drawer', async () => {
    api.taskDetail.mockResolvedValue({ id: 1, task_code: 'OFFLINE', status: 'reviewing', documents: [] })
    api.getResults.mockResolvedValue([])
    api.businessReview.mockResolvedValue(null)
    render(<ConfigProvider><App><MemoryRouter><TaskObjectView taskCode="OFFLINE" /></MemoryRouter></App></ConfigProvider>)

    await waitFor(() => expect(api.taskDetail).toHaveBeenCalled())
    expect(screen.queryByRole('button', { name: /任务事项/ })).toBeNull()
    expect(screen.queryByRole('dialog', { name: '任务事项' })).toBeNull()
  })

  it('scopes review by the selected material and navigates from a parsed field to its related checks without writes', async () => {
    const documents = [
      { id: 1, doc_code: 'DD', type_code: 'DRAWDOWN_INSTRUCTION', fields: { borrower: 'Offline borrower', amount: 300, currency: 'CNY' } },
      { id: 10, doc_code: 'PI-A', type_code: 'PAYMENT_INSTRUCTION', fields: { amount: 100, currency: 'CNY', payee: 'A',
        _parsing_current: { fields: {
          amount: { machine: { key: 'amount', label: '金额', value: 100, kind: 'number', confidence: .99 }, final_value: 100 },
          payee: { machine: { key: 'payee', label: '收款人', value: 'A', kind: 'text', confidence: .99 }, final_value: 'A' },
        } } } },
      { id: 11, doc_code: 'PI-B', type_code: 'PAYMENT_INSTRUCTION', fields: { amount: 200, currency: 'CNY', payee: 'B' } },
    ] as DocumentOut[]
    const checks = [
      { rule_id: 'R16S01', rule_name: '首笔支付金额', rule_no: 16, sub_no: 1, rule_no_name: '支付金额核对', doc: 10, field: 'amount', value: '100' },
      { rule_id: 'R17S01', rule_name: '首笔收款人', rule_no: 17, sub_no: 1, rule_no_name: '收款人核对', doc: 10, field: 'payee', value: 'A' },
      { rule_id: 'R16S02', rule_name: '第二笔支付金额', rule_no: 16, sub_no: 2, rule_no_name: '支付金额核对', doc: 11, field: 'amount', value: '200' },
    ].map(row => ({ ...row, dimension: 'A', status: 'warn', why: '离线导航依据', suggestion: '',
      doc1_type: 'PAYMENT_INSTRUCTION', doc2_type: 'DRAWDOWN_INSTRUCTION',
      detail: [['比较值', row.value, '', { doc_id: row.doc, field_key: row.field }]],
    })) as CheckResult[]
    const findings = checks.map((check, index) => ({ ...syntheticFinding((['pass', 'needs_review', 'fail'] as const)[index], check.rule_id),
      rule_id: check.rule_id, rule_name: check.rule_name,
      risk_level: (['low', 'medium', 'high'] as const)[index],
      related_fields: [{ doc_id: index === 2 ? 11 : 10, field_key: index === 1 ? 'payee' : 'amount' }],
    }))
    api.taskDetail.mockResolvedValue({ id: 1, task_code: 'OFFLINE', status: 'reviewing', borrower: 'Offline borrower', documents, result_counts: {} })
    api.getResults.mockResolvedValue(checks)
    api.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'OFFLINE', findings })
    render(<ConfigProvider theme={{ token: { motion: false } }}><App>
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><TaskObjectView taskCode="OFFLINE" /></MemoryRouter>
    </App></ConfigProvider>)

    const tree = await screen.findByRole('tree', { name: '案件材料' })
    const material = within(tree).getByRole('treeitem', { name: /^支付指令 1/ })
    fireEvent.click(material)
    await waitFor(() => expect(material.getAttribute('aria-selected')).toBe('true'))
    fireEvent.click(screen.getByRole('button', { name: '深度思考', exact: true }))
    const review = within(screen.getByRole('region', { name: '审核明细', exact: true }))
    expect(await review.findByText('正在审核：支付指令 1')).toBeTruthy()
    expect(review.getByRole('button', { name: '高风险 0', exact: true })).toBeTruthy()
    expect(review.getByRole('button', { name: '低风险 1', exact: true })).toBeTruthy()
    expect(tree.querySelector('.rule-risk-tag')).toBeNull()
    fireEvent.click(review.getByRole('button', { name: /支付金额核对/ }))
    expect(await review.findByText('首笔支付金额')).toBeTruthy()
    expect(review.queryByText('第二笔支付金额')).toBeNull()

    fireEvent.click(review.getByRole('button', { name: '高风险 0', exact: true }))
    fireEvent.click(within(screen.getByRole('dialog', { name: '审核明细', exact: true })).getByRole('button', { name: 'Close', exact: true }))
    fireEvent.click(screen.getByRole('tab', { name: /识别与证据/ }))
    fireEvent.click(await screen.findByRole('button', { name: '金额 展开', exact: true }))
    fireEvent.click(screen.getByRole('button', { name: '查看相关核对', exact: true }))
    const relatedReview = within(await screen.findByRole('region', { name: '审核明细', exact: true }))
    expect(await relatedReview.findByText('关联字段：金额')).toBeTruthy()
    expect(relatedReview.getByRole('button', { name: '全部 1', exact: true }).getAttribute('aria-pressed')).toBe('true')
    expect(relatedReview.getByText('支付金额核对')).toBeTruthy()
    expect(relatedReview.queryByText('收款人核对')).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect(api.resolveBusinessReview).not.toHaveBeenCalled()
    expect(api.refreshParsing).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /任务事项/ })).toBeNull()
  }, 120000)
})
