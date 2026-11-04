import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { syntheticRun, syntheticFinding } from './fixtures/synthetic-review'

const { api } = vi.hoisted(() => ({ api: { taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn() } }))
vi.mock('@/api', () => ({ api }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: unknown) => unknown) =>
  selector({ role: 'reviewer', displayName: 'Offline reviewer' }) }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({
  useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }),
}))
import TaskObjectView from '@/views/TaskObjectView'

describe('numbered details inside the existing review page (offline)', () => {
  it('expands one group with both details, current findings, evidence and disposition in place', async () => {
    api.taskDetail.mockResolvedValue({ id: 1, task_code: 'OFFLINE', borrower: 'fixture',
      status: 'reviewing', documents: [], result_counts: {} })
    api.getResults.mockResolvedValue([
      { rule_id: 'R11S01', rule_name: '到期日已填写', rule_no: 11, sub_no: 1,
        rule_no_name: '到期日', dimension: 'A', status: 'pass', why: '已填写', detail: [] },
      { rule_id: 'R11S02', rule_name: '到期日节假日核查', rule_no: 11, sub_no: 2,
        rule_no_name: '到期日', dimension: 'A', status: 'skip', why: '原专项未执行', detail: [] },
    ])
    api.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'OFFLINE', is_current: true,
      findings: [{ ...syntheticFinding('needs_review'), rule_id: 'R11S02', why: '缺适用日历依据',
        reason: '缺适用日历依据',
        evidence: [['适用日历', '合成证据：日历依据待确认', '', { doc_code: 'SYNTHETIC-CALENDAR' }]],
        c1_review: { status: 'needs_review' } }] })
    const view = render(<ConfigProvider theme={{ token: { motion: false } }}><App>
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <TaskObjectView taskCode="OFFLINE" />
      </MemoryRouter>
    </App></ConfigProvider>)
    await screen.findByText('2 条明细')
    const counts = view.container.querySelector('.review-rule-count')!
    expect(counts.textContent).toContain('1 组')
    expect(counts.textContent).toContain('2 条')
    const group = screen.getByText('2 条明细').closest('.ant-collapse-header')!
    expect(group.textContent).toContain('提示')
    fireEvent.click(group)
    await waitFor(() => expect(screen.getAllByText('缺适用日历依据').length).toBeGreaterThan(0))
    expect(screen.getByText('到期日已填写')).toBeTruthy()
    const subRule = screen.getByText('到期日节假日核查').closest('.sub-rule') as HTMLElement
    const rule = within(subRule)
    expect(rule.getAllByText('缺适用日历依据').length).toBeGreaterThan(0)
    expect(rule.getByText(/合成证据：日历依据待确认/)).toBeTruthy()
    expect(rule.getByRole('button', { name: /确认已核实/ })).toBeTruthy()
    expect(subRule.closest('.review-actions-summary')).toBeNull()
    expect(screen.queryByRole('button', { name: '查看审核结论与处置' })).toBeNull()
    expect(screen.queryByText('原专项未执行')).toBeNull()
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  })
})
