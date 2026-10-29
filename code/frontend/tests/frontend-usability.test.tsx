import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DashboardView from '@/views/DashboardView'
import ParsingEvidencePanel from '@/views/task-object/ParsingEvidencePanel'
import { api } from '@/api'
import { useAuthStore } from '@/stores/auth'
import type { DocumentOut } from '@/types'

vi.mock('@/api', () => ({ api: { listTasks: vi.fn(), listParseRuns: vi.fn().mockResolvedValue([]) } }))

beforeEach(() => {
  vi.mocked(api.listTasks).mockReset()
  vi.mocked(api.listParseRuns).mockResolvedValue([])
  useAuthStore.setState({ role: 'reviewer', displayName: '测试审核人' })
})

describe('待办空状态与恢复', () => {
  it('失败不显示零任务，重试成功后才显示真实空库提示', async () => {
    vi.mocked(api.listTasks).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce([])
    render(<MemoryRouter><DashboardView /></MemoryRouter>)
    await screen.findByText('任务列表加载失败')
    expect(screen.queryByText('暂无审核任务')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '重新加载' }))
    await screen.findByText('暂无审核任务')
    expect(api.listTasks).toHaveBeenCalledTimes(2)
    expect(screen.getByText('经办人提交材料后，任务会显示在这里。')).toBeTruthy()
  })

  it('筛选无结果提供清除入口，并恢复真实任务列表', async () => {
    vi.mocked(api.listTasks).mockResolvedValue([{ id: 1, task_code: '2026-0006', status: 'pending', borrower: '真实任务' }])
    render(<MemoryRouter><DashboardView /></MemoryRouter>)
    await screen.findByText('2026-0006')
    fireEvent.change(screen.getByPlaceholderText('任务编号'), { target: { value: 'no-match' } })
    fireEvent.click(screen.getByRole('button', { name: /查询/ }))
    await screen.findByText('没有符合筛选条件的任务')
    fireEvent.click(screen.getByRole('button', { name: '清除全部筛选' }))
    await screen.findByText('2026-0006')
    expect(api.listTasks).toHaveBeenCalledTimes(1)
  })
})

describe('字段筛选保留当前值和真实定位', () => {
  const documents: DocumentOut[] = [
    { id: 1, doc_code: 'PAY-1', type_code: 'PAYMENT_INSTRUCTION', pdf_file: 'uploads/pay.pdf', fields: {},
      field_decisions: { currency: { value: 'CNY', value_origin: 'code', verification_status: 'accepted',
        source: { page: 1, bbox: [0.1, 0.1, 0.2, 0.2] } } } },
    { id: 2, doc_code: 'PAY-2', type_code: 'PAYMENT_INSTRUCTION', pdf_file: 'uploads/other.pdf', fields: {},
      field_decisions: { amount: { value: '90071992547409.93', value_origin: 'ai', verification_status: 'conflict',
        reminder: '核对原件', source: null } } },
  ]

  it('筛选会展开第二份匹配材料，金额不丢精度，查看缺坐标原件不造框', async () => {
    const locate = vi.fn()
    render(<ParsingEvidencePanel documents={documents} onLocate={locate} />)
    fireEvent.click(screen.getByRole('radio', { name: /待核实/ }))
    await screen.findByText('90071992547409.93')
    expect(screen.queryByText('CNY')).toBeNull()
    expect(screen.getByText('显示 1 / 2 个字段')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '查看原件' }))
    expect(locate).toHaveBeenCalledWith(expect.objectContaining({ doc_code: 'PAY-2', pdf_file: 'uploads/other.pdf' }))
    expect(locate.mock.calls[0][0].bbox).toBeUndefined()
    const material = screen.getByRole('button', { name: /支付指令 1 \/ 1 个字段/ })
    fireEvent.click(material)
    expect(material.getAttribute('aria-expanded')).toBe('false')
    fireEvent.click(material)
    expect(material.getAttribute('aria-expanded')).toBe('true')
  })

  it('搜索材料编号和工作值，清除后恢复原始字段且不修改数据', async () => {
    const before = JSON.stringify(documents)
    render(<ParsingEvidencePanel documents={documents} onLocate={vi.fn()} />)
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索字段' }), { target: { value: 'PAY-2' } })
    await screen.findByText('90071992547409.93')
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索字段' }), { target: { value: 'nothing' } })
    expect(screen.getByText('没有符合条件的字段')).toBeTruthy()
    fireEvent.click(screen.getAllByRole('button', { name: '清除字段筛选' })[0])
    await waitFor(() => expect(screen.getByText('CNY')).toBeTruthy())
    expect(JSON.stringify(documents)).toBe(before)
  })
})
