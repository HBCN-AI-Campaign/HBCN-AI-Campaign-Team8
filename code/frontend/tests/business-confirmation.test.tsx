import { useEffect } from 'react'
import { App } from 'antd'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import CreateTaskView from '@/views/CreateTaskView'
import { api } from '@/api'
import type { ParseResult } from '@/types'
import type { RuleSet } from '@/review-config/types'

const fixture = vi.hoisted(() => ({ business: 'disbursement', navigate: vi.fn() }))
vi.mock('react-router-dom', async original => ({ ...await original<object>(), useNavigate: () => fixture.navigate }))
vi.mock('@/api', () => ({ api: { resumeParseRun: vi.fn(), createTask: vi.fn(), searchCustomers: vi.fn() },
  apiErrorMessage: (error: Error) => error.message }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))
// Freeze the selected business; exercise the existing confirmation form and saved payload.
vi.mock('@/review-config/RuleSetSelector', () => ({ default: (props: {
  onChange: (id: string) => void; onLoaded: (items: RuleSet[]) => void;
}) => {
  useEffect(() => { void Promise.resolve().then(() => {
    props.onChange(fixture.business)
    props.onLoaded([{ id: fixture.business, name: '隔离测试业务', enabled: true,
      business_stage: 'pre_loan', version: 1, definition: {} }])
  }) }, [])
  return null
} }))
afterEach(() => { cleanup(); vi.clearAllMocks(); window.history.replaceState({}, '', '/') })

it.each(['disbursement', 'guarantee_corporate', 'guarantee_personal'])(
  'A2 confirmation only edits loan drawdown for %s', async business => {
    fixture.business = business
    const run = 'b'.repeat(32)
    window.history.replaceState({}, '', `/?run=${run}`)
    const parsed: ParseResult = { suggested_task_code: 'TEST-A2', suggested_borrower: 'Synthetic Customer',
      suggested_currency: 'USD', suggested_amount: '12345.67', parse_run_id: run, review_config: { rule_set_id: business },
      documents: [{ doc_code: 'DOC-A2', type_code: 'FOL', type_label: '授信函',
        source_filename: 'synthetic.pdf', pdf_file: 'uploads/synthetic.pdf', fields: [
          { key: 'test_field', label: '真实定义字段', kind: 'text', confidence: .8, value: '原解析值', status: 'accepted' },
        ] }] }
    vi.mocked(api.resumeParseRun).mockResolvedValue(parsed)
    vi.mocked(api.createTask).mockResolvedValue({ task_code: 'TEST-A2', customer_no: 'TEST' } as Awaited<ReturnType<typeof api.createTask>>)
    render(<App><CreateTaskView /></App>)
    const field = await screen.findByLabelText('真实定义字段')
    expect((field as HTMLInputElement).value).toBe('原解析值')
    const guarantee = business !== 'disbursement'
    if (guarantee) {
      expect(screen.queryByText('提款币种')).toBeNull()
      expect(screen.queryByLabelText('任务提款金额')).toBeNull()
    } else {
      expect(screen.getByText('提款币种')).toBeTruthy()
      fireEvent.change(screen.getByLabelText('任务提款金额'), { target: { value: '12345.68' } })
    }
    fireEvent.change(screen.getByLabelText('本次客户号'), { target: { value: 'TEST' } })
    fireEvent.change(screen.getByLabelText('本次客户中文名称'), { target: { value: '隔离测试' } })
    fireEvent.change(screen.getByLabelText('本次客户英文名称'), { target: { value: 'Synthetic Customer' } })
    fireEvent.click(screen.getByRole('button', { name: /保存任务/ }))
    await waitFor(() => expect(api.createTask).toHaveBeenCalledWith(expect.objectContaining({
      rule_set_id: business, drawdown_currency: guarantee ? '' : 'USD',
      drawdown_amount: guarantee ? null : '12345.68',
      documents: [expect.objectContaining({ fields: { test_field: '原解析值' } })],
    })))
    expect(parsed.suggested_amount).toBe('12345.67')
  },
)
