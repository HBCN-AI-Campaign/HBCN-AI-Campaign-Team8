import { App, ConfigProvider } from 'antd'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, it, vi } from 'vitest'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'

const { api, http } = vi.hoisted(() => ({
  api: { taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn() },
  http: { get: vi.fn((path: string) => Promise.resolve({ data: path.endsWith('/subjects')
    ? { subjects: [], shared_document_ids: [] }
    : path.endsWith('/review-config')
      ? { rule_set_id: 'guarantee_corporate', assistant_fill_enabled: false, privacy_enabled: false }
      : { groups: [], materials: [], events: [], versions: [], current: null, can_edit: false } })) },
}))
vi.mock('@/api', () => ({ api, http }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: unknown) => unknown) =>
  selector({ role: 'reviewer', displayName: 'Isolated reviewer' }) }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ matchers: [] }) }))
import TaskObjectView from '@/views/TaskObjectView'

it('opens both same-rule subject findings once in the real workspace detail panel', async () => {
  const findings = ['甲公司', '乙公司'].map((name, index) => ({ ...syntheticFinding('pass'),
    rule_id: 'CGT_RULE_1', finding_id: `CGT_RULE_1__subject${index}`, subject_id: `subject${index}`, subject_label: name,
    rule_name: '保证责任核对', reason: `${name}独立结论`, risk_level: 'low',
  }))
  api.taskDetail.mockResolvedValue({ id: 1, task_code: 'ISOLATED', status: 'reviewing',
    rule_set_id: 'guarantee_corporate', documents: [] })
  api.getResults.mockResolvedValue(findings.map(item => ({ rule_id: item.rule_id, rule_name: item.rule_name,
    rule_no: 1, sub_no: 1, dimension: 'G', status: 'warn', why: '旧计算', suggestion: '', detail: [] })))
  api.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'ISOLATED', findings, review_summary: { sections: [{
    key: 'general', items: findings.map(item => ({ key: item.finding_id, reason: item.reason,
      finding_ids: [item.finding_id], status: item.status })),
  }] } })
  render(<ConfigProvider theme={{ token: { motion: false } }}><App><MemoryRouter>
    <TaskObjectView taskCode="ISOLATED" />
  </MemoryRouter></App></ConfigProvider>)
  const summary = await screen.findByRole('region', { name: '担保审核概览' })
  const target = await within(summary).findByText('乙公司独立结论')
  fireEvent.click(target.closest('button')!)
  const dialog = await screen.findByRole('dialog', { name: '审核明细' })
  expect(within(dialog).getAllByText('保证责任核对')).toHaveLength(2)
  expect(within(dialog).getByText('甲公司')).toBeTruthy()
  expect(within(dialog).getByText('乙公司')).toBeTruthy()
  expect(await within(dialog).findByText('乙公司独立结论')).toBeTruthy()
  expect(within(dialog).getByText('显示 2 项主体审核')).toBeTruthy()
})
