import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'
import { syntheticRun } from './fixtures/synthetic-review'

const { api, auth } = vi.hoisted(() => ({
  api: { taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
    listReviewers: vi.fn(), submitReview: vi.fn() },
  auth: { role: 'operator', userId: 101, displayName: 'Synthetic maker' },
}))
vi.mock('@/api', () => ({ api, http: { get: () => Promise.resolve({ data: { groups: [] } }) },
  apiErrorMessage: (_: unknown, fallback: string) => fallback }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: typeof auth) => unknown) => selector(auth) }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/WorkbenchAssistant', () => ({ default: () => null }))
vi.mock('@/views/task-object/TaskMailPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/MaterialSidebar', () => ({ default: () => null, materialDisplayName: () => '' }))
vi.mock('@/views/task-object/BusinessReviewPanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/PaymentReviewSummary', () => ({ default: () => null }))
vi.mock('@/views/task-object/ParsingEvidencePanel', () => ({ default: () => null }))
vi.mock('@/views/task-object/hooks/useObjectGraph', () => ({ useObjectGraph: () => ({ nodes: [], supports: [], headerFacts: {} }) }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ matchers: [] }) }))
import TaskObjectView from '@/views/TaskObjectView'

beforeEach(() => { vi.clearAllMocks(); auth.role = 'operator' })
it('the maker task header submits and updates its actual status without clearing review findings', async () => {
  const task = { id: 1, task_code: 'SYNTHETIC', status: 'ai_reviewing', submitted_by: 101,
    borrower: 'Synthetic borrower', documents: [], drawdown_currency: 'CNY', drawdown_amount: null }
  api.taskDetail.mockResolvedValue(task)
  api.getResults.mockResolvedValue([])
  api.businessReview.mockResolvedValue(syntheticRun) // Includes unresolved items: submission adds no new gate.
  api.listReviewers.mockResolvedValue([{ id: 103, display_name: 'Synthetic checker' }])
  api.submitReview.mockResolvedValue({ ...task, status: 'to_recheck', assigned_reviewer_id: 103 })
  render(<ConfigProvider theme={{ token: { motion: false } }}><App><MemoryRouter>
    <TaskObjectView taskCode="SYNTHETIC" />
  </MemoryRouter></App></ConfigProvider>)
  fireEvent.click(await screen.findByRole('button', { name: '提交终审', exact: true }))
  await screen.findByText('Synthetic checker')
  fireEvent.click(screen.getByRole('button', { name: '确认提交' }))
  await waitFor(() => expect(api.submitReview).toHaveBeenCalledWith('SYNTHETIC', 103))
  await waitFor(() => expect(screen.queryByRole('button', { name: '提交终审', exact: true })).toBeNull())
  expect(screen.getByText('待复核')).toBeTruthy()
})

it.each(['ai_reviewing', 'to_recheck'])('checker archive availability matches %s stage', async status => {
  auth.role = 'reviewer'
  api.taskDetail.mockResolvedValue({ id: 1, task_code: 'SYNTHETIC', status,
    borrower: 'Synthetic borrower', documents: [], drawdown_currency: 'CNY', drawdown_amount: null })
  api.getResults.mockResolvedValue([])
  api.businessReview.mockResolvedValue({ ...syntheticRun, findings: syntheticRun.findings.slice(0, 1) })
  render(<ConfigProvider theme={{ token: { motion: false } }}><App><MemoryRouter>
    <TaskObjectView taskCode="SYNTHETIC" />
  </MemoryRouter></App></ConfigProvider>)
  const button = await screen.findByRole('button', { name: /关闭归档/ }) as HTMLButtonElement
  await waitFor(() => expect(api.businessReview).toHaveBeenCalled())
  await waitFor(() => expect(button.disabled).toBe(status !== 'to_recheck'))
  expect(screen.queryByRole('button', { name: '提交终审', exact: true })).toBeNull()
})
