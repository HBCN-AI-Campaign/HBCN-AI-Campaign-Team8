import { App } from 'antd'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DashboardView from '@/views/DashboardView'
import CreateTaskView from '@/views/CreateTaskView'
import { api } from '@/api'
import { useAuthStore } from '@/stores/auth'
import { readParseRun, rememberParseRun } from '@/parsing/runStorage'
import type { ParseRunSummary, TaskOut } from '@/types'

vi.mock('@/api', () => ({ api: {
  listTasks: vi.fn(), listParseRuns: vi.fn(), continueParseTask: vi.fn(),
  materialSets: vi.fn().mockResolvedValue({ configured: false, sets: [] }),
} }))
vi.mock('@/components/PdfSourceViewer', () => ({ default: () => null }))

const token = (sub: string, version = 1) => `synthetic.${btoa(JSON.stringify({ sub, version }))}.signature`
const run: ParseRunSummary = {
  id: 'a'.repeat(32), state: 'running', create_task: true, filenames: ['隔离合成材料.pdf'],
  progress: { stage: 'ocr', page: 2, total_pages: 4 }, task_state: null, task_code: null,
}
const dashboard = () => render(<App><MemoryRouter><DashboardView /></MemoryRouter></App>)

beforeEach(() => {
  vi.clearAllMocks()
  useAuthStore.setState({ token: token('operator-one'), role: 'operator', displayName: '经办人' })
  vi.mocked(api.listTasks).mockResolvedValue([])
  vi.mocked(api.listParseRuns).mockResolvedValue([run])
})

describe('已接收材料的持久进度', () => {
  it.each(['operator', 'reviewer'] as const)('失活投影：%s退出重登从服务端恢复中断与等待恢复说明，不自动提交', async role => {
    useAuthStore.setState({ token: token(role), role })
    const first = dashboard()
    await screen.findByText('隔离合成材料.pdf')
    first.unmount()
    const detail = '后台执行进程已失活，等待后台恢复。'
    vi.mocked(api.listParseRuns).mockResolvedValue([{ ...run, execution: {
      id: run.id, job_id: 1, stage: 'parse', status: 'interrupted', attempts: 1,
      retryable: false, detail, native_status: 'doing', recovery_pending: true,
      last_heartbeat: '2026-10-29T00:00:00Z',
    } }])
    useAuthStore.setState({ token: token(role, 2) })
    dashboard()
    await screen.findByText(detail)
    expect(screen.getByText('解析已中断')).toBeTruthy()
    expect(screen.queryByText(/后台正在处理|正在识别文字/)).toBeNull()
    expect(screen.queryByRole('button', { name: /重试解析|继续保存/ })).toBeNull()
    expect(api.listParseRuns).toHaveBeenCalledTimes(2)
    expect(api.continueParseTask).not.toHaveBeenCalled()
  })

  it('离开后重新进入从服务器找回进度，不把正在处理误报成第一笔尚未提交', async () => {
    const first = dashboard()
    await screen.findByText('隔离合成材料.pdf')
    expect(screen.getByText('暂无可显示的审核任务，请查看上方材料处理记录')).toBeTruthy()
    expect(screen.queryByText('暂无审核任务')).toBeNull()
    expect(screen.queryByRole('button', { name: '发起第一笔审核' })).toBeNull()
    first.unmount()
    useAuthStore.setState({ token: token('operator-one', 2) })
    dashboard()
    await screen.findByText('隔离合成材料.pdf')
    expect(api.listParseRuns).toHaveBeenCalledTimes(2)
    expect(api.continueParseTask).not.toHaveBeenCalled()
    expect(screen.getByText(/数量仅统计已保存的审核任务/)).toBeTruthy()
  })

  it('经办人显式继续保存才触发请求，等待期间不能重复提交', async () => {
    vi.mocked(api.listParseRuns).mockResolvedValue([{ ...run, state: 'completed', task_state: 'failed', detail: '隔离测试：保存失败，解析仍保留' }])
    vi.mocked(api.continueParseTask).mockReturnValue(new Promise(() => {}))
    dashboard()
    await screen.findByText('隔离测试：保存失败，解析仍保留')
    expect(screen.getByText('暂无可显示的审核任务，请查看上方材料处理记录')).toBeTruthy()
    const resume = screen.getByRole('button', { name: '继续保存' }) as HTMLButtonElement
    fireEvent.click(resume)
    await waitFor(() => expect(api.continueParseTask).toHaveBeenCalledWith(run.id))
    expect(resume.disabled).toBe(true)
    expect(api.continueParseTask).toHaveBeenCalledTimes(1)
  })

  it('审核人重新登录能看到上传状态，只能查看不能代经办人提交', async () => {
    useAuthStore.setState({ token: token('reviewer'), role: 'reviewer' })
    vi.mocked(api.listParseRuns).mockResolvedValue([{ ...run, state: 'completed', task_state: 'failed', detail: '隔离测试：保存失败，解析仍保留' }])
    dashboard()
    await screen.findByText('隔离测试：保存失败，解析仍保留')
    expect(screen.getByText('暂无可显示的审核任务，请查看上方材料处理记录')).toBeTruthy()
    expect(screen.getByText('隔离合成材料.pdf')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '继续保存' })).toBeNull()
    expect(api.continueParseTask).not.toHaveBeenCalled()
  })

  it('处理记录读取失败明确说明状态未知，重试成功后恢复真实进度', async () => {
    vi.mocked(api.listParseRuns).mockRejectedValueOnce(new Error('isolated unavailable')).mockResolvedValue([run])
    dashboard()
    await screen.findByText('上传处理记录加载失败')
    expect(screen.queryByText('暂无审核任务')).toBeNull()
    expect(screen.queryByRole('button', { name: '发起第一笔审核' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '重新加载处理记录' }))
    await screen.findByText('隔离合成材料.pdf')
    expect(screen.queryByText('上传处理记录加载失败')).toBeNull()
  })

  it('换账号后丢弃前一账号迟到的任务和上传摘要', async () => {
    let oldTasks!: (tasks: TaskOut[]) => void
    let oldRuns!: (runs: ParseRunSummary[]) => void
    vi.mocked(api.listTasks).mockReturnValueOnce(new Promise(resolve => { oldTasks = resolve })).mockResolvedValue([])
    vi.mocked(api.listParseRuns).mockReturnValueOnce(new Promise(resolve => { oldRuns = resolve })).mockResolvedValue([])
    dashboard()
    await act(async () => useAuthStore.setState({ token: token('operator-two'), role: 'operator' }))
    await screen.findByText('暂无审核任务')
    await act(async () => {
      oldTasks([{ id: 1, task_code: 'OLD-ACCOUNT', borrower: '旧账号', status: 'pending' } as TaskOut])
      oldRuns([{ ...run, filenames: ['旧账号材料.pdf'] }])
    })
    expect(screen.queryByText('OLD-ACCOUNT')).toBeNull()
    expect(screen.queryByText('旧账号材料.pdf')).toBeNull()
  })

  it('已保存任务只显示正式任务行，不重复显示为待处理上传', async () => {
    vi.mocked(api.listTasks).mockResolvedValue([{ id: 1, task_code: 'SYNTHETIC-SAVED', borrower: '隔离主体', status: 'pending' } as TaskOut])
    vi.mocked(api.listParseRuns).mockResolvedValue([{ ...run, state: 'completed', task_state: 'completed', task_code: 'SYNTHETIC-SAVED' }])
    dashboard()
    await screen.findByText('SYNTHETIC-SAVED')
    expect(screen.queryByText('隔离合成材料.pdf')).toBeNull()
    expect(screen.queryByRole('button', { name: '继续保存' })).toBeNull()
  })

  it('统一后端状态：已有正式任务也保留尚未完成的初审阶段', async () => {
    vi.mocked(api.listTasks).mockResolvedValue([{ id: 1, task_code: 'SYNTHETIC-SAVED', borrower: '隔离主体', status: 'pending' } as TaskOut])
    vi.mocked(api.listParseRuns).mockResolvedValue([{ ...run, state: 'completed', task_state: 'completed', task_code: 'SYNTHETIC-SAVED',
      execution: { id: run.id, job_id: 1, stage: 'parse', status: 'completed', attempts: 1, retryable: false },
      task_execution: { id: 'b'.repeat(32), job_id: 2, stage: 'review', status: 'failed', attempts: 3, retryable: true },
    }])
    dashboard()
    await screen.findByText('SYNTHETIC-SAVED')
    expect(screen.getByText('隔离合成材料.pdf')).toBeTruthy()
    expect(screen.getByText('初审失败')).toBeTruthy()
    expect(api.continueParseTask).not.toHaveBeenCalled()
  })
})

describe('解析编号恢复提示', () => {
  it('同账号重新登录能读回编号，不与其他账号共用，也不保存业务内容', async () => {
    rememberParseRun(token('operator-one'), run.id)
    expect(readParseRun(token('operator-one', 2))).toBe(run.id)
    expect(readParseRun(token('operator-two'))).toBe('')
    expect(readParseRun('invalid-token')).toBe('')
    expect(Array.from({ length: localStorage.length }, (_, index) => localStorage.getItem(localStorage.key(index)!))).toEqual([run.id])
    render(<App><MemoryRouter><CreateTaskView /></MemoryRouter></App>)
    fireEvent.click(screen.getByText('恢复已有解析（次级入口）'))
    expect((screen.getByLabelText('解析任务编号') as HTMLInputElement).value).toBe(run.id)
    await act(async () => useAuthStore.setState({ token: token('operator-two') }))
    expect((screen.getByLabelText('解析任务编号') as HTMLInputElement).value).toBe('')
  })
})
