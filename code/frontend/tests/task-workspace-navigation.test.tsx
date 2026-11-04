import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { App, ConfigProvider } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import type { CheckResult, DocumentOut } from '@/types'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'

const { api } = vi.hoisted(() => ({ api: {
  taskDetail: vi.fn(), getResults: vi.fn(), businessReview: vi.fn(),
  runBusinessReview: vi.fn(), resolveBusinessReview: vi.fn(), refreshParsing: vi.fn(),
} }))
vi.mock('@/api', () => ({ api }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (state: unknown) => unknown) =>
  selector({ role: 'reviewer', displayName: 'Offline reviewer' }) }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
vi.mock('@/views/task-object/glossary/useGlossary', () => ({ useGlossary: () => ({ matchers: [] }) }))
import TaskObjectView from '@/views/TaskObjectView'

describe('reference workspace navigation (isolated synthetic)', () => {
  it('keeps material risks separate, opens all field relationships, and reaches existing disposition without executing review', async () => {
    const documents = [
      { id: 1, doc_code: 'DD', type_code: 'DRAWDOWN_INSTRUCTION', fields: { borrower: 'Offline borrower', amount: 300, currency: 'CNY' } },
      { id: 10, doc_code: 'PI-A', type_code: 'PAYMENT_INSTRUCTION', fields: { amount: 100, currency: 'CNY', payee: 'A' } },
      { id: 11, doc_code: 'PI-B', type_code: 'PAYMENT_INSTRUCTION', fields: { amount: 200, currency: 'CNY', payee: 'B' } },
    ] as DocumentOut[]
    const checks = [10, 11].map((id, index) => ({ rule_id: `R16S0${index + 1}`, rule_name: `支付金额 ${id}`,
      rule_no: 16, sub_no: index + 1, rule_no_name: '支付金额核对', dimension: 'A', status: 'warn',
      doc1_type: 'PAYMENT_INSTRUCTION', doc2_type: 'DRAWDOWN_INSTRUCTION', why: `offline ${id}`, suggestion: '',
      detail: [['金额', id === 10 ? '100' : '200', '', { doc_id: id, field_key: 'amount' }]],
    })) as CheckResult[]
    const findings = checks.map((check, index) => ({ ...syntheticFinding('needs_review', check.rule_id),
      rule_id: check.rule_id, rule_name: check.rule_name, risk_level: index === 0 ? 'low' as const : 'high' as const,
      related_fields: [{ doc_id: index === 0 ? 10 : 11, field_key: 'amount' }],
    }))
    api.taskDetail.mockResolvedValue({ id: 1, task_code: 'OFFLINE', status: 'reviewing', borrower: 'Offline borrower',
      documents, result_counts: {} })
    api.getResults.mockResolvedValue(checks)
    api.businessReview.mockResolvedValue({ ...syntheticRun, task_code: 'OFFLINE', findings })
    const view = render(<ConfigProvider theme={{ token: { motion: false } }}><App>
      <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <TaskObjectView taskCode="OFFLINE" />
      </MemoryRouter>
    </App></ConfigProvider>)
    await screen.findByRole('region', { name: '业务概览' })
    fireEvent.click(await screen.findByRole('button', { name: 'PI-A' }))
    const reviewPanel = within(screen.getByRole('tabpanel'))
    const overview = reviewPanel.getByRole('region', { name: '业务概览' })
    expect(overview.querySelector('.tbo-risk-high')).toBeNull()
    expect(overview.querySelector('.tbo-risk-low')).toBeTruthy()
    fireEvent.click(reviewPanel.getByRole('button', { name: '高风险 0' }))
    fireEvent.click(within(overview).getByRole('button', { name: /金额 100/ }))
    expect(await reviewPanel.findByText('关联字段：金额')).toBeTruthy()
    expect(reviewPanel.getByRole('button', { name: '全部 1' }).getAttribute('aria-pressed')).toBe('true')
    expect(reviewPanel.getByText('支付金额核对')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '任务事项 2' }))
    const drawer = await screen.findByRole('dialog', { name: '任务事项' })
    const pending = within(drawer).getByText('R16S01 · 支付金额 10').closest('.task-pending-item') as HTMLElement
    fireEvent.click(within(pending).getByRole('button', { name: '查看处理' }))
    await waitFor(() => expect(view.container.querySelector('#business-finding-R16S01')).toBeTruthy())
    expect(api.runBusinessReview).not.toHaveBeenCalled()
    expect(api.resolveBusinessReview).not.toHaveBeenCalled()
    expect(api.refreshParsing).not.toHaveBeenCalled()
  })
})
