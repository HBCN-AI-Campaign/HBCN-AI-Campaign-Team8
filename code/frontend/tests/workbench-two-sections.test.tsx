import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { syntheticRun, syntheticFinding } from './fixtures/synthetic-review'

const { api, http } = vi.hoisted(() => ({ api: { taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn() }, http: { get: vi.fn() } }))
vi.mock('@/api', () => ({ api, http }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: unknown) => unknown) => selector({ role: 'operator' }) }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: ({ visible, source }: { visible: boolean; source?: { pdf_file?: string } }) =>
  visible ? <div role="dialog" aria-label="原件查看器">{source?.pdf_file}</div> : null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ matchers: [] }) }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
import TaskObjectView from '@/views/TaskObjectView'

it('opens both mapped and standalone findings from the brief list, keeping full evidence and disposition in one detail area', async () => {
  http.get.mockResolvedValue({ data: {} })
  api.taskDetail.mockResolvedValue({ id: 1, task_code: 'OFFLINE', borrower: 'fixture', status: 'reviewing', documents: [], result_counts: {} })
  api.getResults.mockResolvedValue([
    { rule_id: 'R11S01', rule_name: '已通过的比较', rule_no: 11, sub_no: 1, rule_no_name: '日期', dimension: 'A', status: 'pass', why: '正常', detail: [] },
    { rule_id: 'R11S02', rule_name: '待核实的比较', rule_no: 11, sub_no: 2, rule_no_name: '日期', dimension: 'A', status: 'warn', why: '原检查',
      detail: [['日期', '离线比较值', '', { doc_id: 8, doc_code: 'PI1', field_key: 'date', pdf_file: 'uploads/isolated-test/payment.pdf', page: 2, bbox: [0.1, 0.2, 0.4, 0.3] }]], rule_text: '日期规则正文' },
    { rule_id: 'R12S01', rule_name: '单条金额核对', rule_no: 12, sub_no: 1, rule_no_name: '单条金额核对', dimension: 'A', status: 'warn', why: '单条比较说明', detail: [] },
  ])
  const rows = [
    { ...syntheticFinding('pass'), risk_level: 'low' as const, finding_id: 'low', rule_id: 'R11S01', rule_name: '已通过的比较', reason: '低风险唯一说明' },
    { ...syntheticFinding('needs_review'), risk_level: 'medium' as const, finding_id: 'mapped', rule_id: 'R11S02', rule_name: '待核实的比较', reason: '完整日期分析', why: '完整日期分析', risk_reason: '日期风险说明', c1_review: { status: 'needs_review' }, evidence: [] },
    { ...syntheticFinding('fail'), risk_level: 'high' as const, finding_id: 'standalone', rule_id: 'EXTRA', rule_name: '独立专项检查', reason: '完整专项分析', why: '完整专项分析', evidence: [] },
  ]
  api.businessReview.mockResolvedValue({ ...syntheticRun, findings: rows, review_summary: { schema: 'business-review-summary/1', sections: [{ key: 'general', items: rows.filter(row => row.status !== 'pass').map(row => ({ key: row.finding_id, title: row.rule_name, finding_ids: [row.finding_id], status: row.status, risk_level: row.risk_level })) }] } })
  const view = render(<ConfigProvider theme={{ token: { motion: false } }}><App><MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><TaskObjectView taskCode="OFFLINE" /></MemoryRouter></App></ConfigProvider>)
  const brief = await screen.findByRole('region', { name: '审核要点', exact: true })
  const details = screen.getByRole('region', { name: '审核明细', exact: true })
  expect(view.container.querySelector('.tbo-trace')).toBeNull()
  expect(screen.queryByRole('button', { name: /任务事项/ })).toBeNull()
  expect(screen.queryByRole('dialog', { name: '任务事项' })).toBeNull()
  expect(screen.queryByText('全部规则与字段比较')).toBeNull()
  expect(screen.queryByText('审核结论、证据与处置')).toBeNull()
  expect(brief.textContent).not.toContain('完整日期分析')
  const groupHeader = within(details).getByText('2 条明细').closest('.ant-collapse-header')!
  expect(groupHeader.getAttribute('aria-expanded')).toBe('true')
  const low = within(details).getByText('已通过的比较').closest('details')!
  expect(low.open).toBe(false)
  const mapped = within(details).getByText('待核实的比较').closest('.sub-rule-disclosure')!
  expect(mapped.hasAttribute('open')).toBe(true)
  const standalone = within(details).getByText('独立专项检查').closest('.ant-collapse-item')!
  expect(standalone.querySelector('.ant-collapse-header')!.getAttribute('aria-expanded')).toBe('true')
  expect(standalone.textContent).toContain('高风险')
  fireEvent.click(within(brief).getByRole('button', { name: /待核实的比较/ }))
  expect(await within(details).findByText('完整日期分析')).toBeTruthy()
  expect(within(details).getAllByText('完整日期分析')).toHaveLength(1)
  const analysis = within(mapped).getByText('完整分析与提醒').closest('details')!
  const comparisonTable = within(mapped).getByText('离线比较值').closest('table')!
  expect(comparisonTable.compareDocumentPosition(analysis) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  expect(analysis.open).toBe(false)
  expect(within(mapped).getByText('日期风险说明').closest('details')).toBe(analysis)
  const disposition = within(mapped).getByText('处置与记录').closest('details')!
  expect(disposition.open).toBe(false)
  expect(within(details).queryByRole('textbox')).toBeNull()
  const originals = within(details).getAllByRole('button', { name: /看原文/ })
  expect(originals).toHaveLength(1)
  expect(originals[0].closest('table')).toBeTruthy()
  fireEvent.click(originals[0])
  expect(await screen.findByRole('dialog', { name: '原件查看器' })).toHaveProperty('textContent', 'uploads/isolated-test/payment.pdf')
  const currentHeader = within(details).getByText('2 条明细').closest('.ant-collapse-header')!
  fireEvent.click(currentHeader)
  expect(currentHeader.getAttribute('aria-expanded')).toBe('false')
  fireEvent.click(within(brief).getByRole('button', { name: /待核实的比较/ }))
  await waitFor(() => expect(within(details).getByText('2 条明细').closest('.ant-collapse-header')!.getAttribute('aria-expanded')).toBe('true'))
  expect(api.runBusinessReview).not.toHaveBeenCalled()
  expect(api.resolveBusinessReview).not.toHaveBeenCalled()
  const currentMapped = within(details).getByText('待核实的比较').closest('.sub-rule-disclosure')!
  fireEvent.click(within(currentMapped).getByText('处置与记录'))
  api.runBusinessReview.mockResolvedValue({ ...syntheticRun, findings: rows })
  fireEvent.click(within(currentMapped).getByRole('button', { name: /重新审核本项/ }))
  await waitFor(() => expect(api.runBusinessReview).toHaveBeenCalledWith('OFFLINE', undefined, ['mapped']))
})
