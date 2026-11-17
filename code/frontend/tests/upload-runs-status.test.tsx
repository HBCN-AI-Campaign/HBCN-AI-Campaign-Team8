import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import UploadRunsPanel from '@/components/UploadRunsPanel'
import type { ParseRunSummary } from '@/types'

// Isolated synthetic receipts; no files, backend, OCR or model calls.
const baseRun: ParseRunSummary = {
  id: 'synthetic-upload-status', filenames: ['隔离状态测试.pdf'], create_task: true,
  state: 'completed', task_state: null, task_code: null,
}

function panel(run: Partial<ParseRunSummary>, isOperator = false) {
  const props = {
    runs: [{ ...baseRun, ...run }], isOperator, loading: false, failed: false, resuming: '',
    onRefresh: vi.fn(), onContinue: vi.fn(), onOpen: vi.fn(), onInspect: vi.fn(),
  }
  const view = render(<UploadRunsPanel {...props} />)
  return { ...view, props, row: screen.getByText('隔离状态测试.pdf').closest('tr')! }
}

describe.each([true, false])('上传状态展示（isOperator=%s）', isOperator => {
  it.each([
    { state: 'queued' as const },
    { state: 'completed' as const, task_state: 'queued' as const },
  ])('排队不宣称正在执行：%j', run => {
    const { row, props } = panel(run, isOperator)
    expect(within(row).getAllByText('已排队，等待后台处理')).toHaveLength(2)
    expect(within(row).queryByText(/后台正在处理/)).toBeNull()
    expect(within(row).queryByRole('button', { name: '继续保存' })).toBeNull()
    expect(props.onContinue).not.toHaveBeenCalled()
  })

  it.each([
    { run: { state: 'running' as const, progress: { stage: 'ocr', page: 2, total_pages: 7 } },
      stage: '正在识别文字 · 第 2/7 页' },
    { run: { state: 'completed' as const, task_state: 'running' as const },
      stage: '正在保存任务并执行首次初审' },
  ])('运行时展示服务端当前阶段：$stage', ({ run, stage }) => {
    const { row, props } = panel(run, isOperator)
    expect(within(row).getByText(stage)).toBeTruthy()
    expect(within(row).getByText('后台正在处理，无需重复提交')).toBeTruthy()
    expect(within(row).queryByRole('button', { name: '继续保存' })).toBeNull()
    expect(props.onContinue).not.toHaveBeenCalled()
  })

  it.each([
    { task_state: 'failed' as const, status: '任务处理失败，解析结果已保留', hint: '处理失败，请经办人查看具体原因后处理' },
    { task_state: 'interrupted' as const, status: '任务处理已中断，解析结果已保留', hint: '处理已中断，请经办人查看具体原因后处理' },
  ])('任务处理 $task_state 不显示后台处理中', ({ task_state, status, hint }) => {
    const { row, props } = panel({ task_state, detail: '隔离测试：后台返回的错误原因' }, isOperator)
    expect(within(row).getByText(status)).toBeTruthy()
    expect(within(row).getByText('隔离测试：后台返回的错误原因')).toBeTruthy()
    expect(within(row).queryByText(/后台正在处理/)).toBeNull()
    expect(props.onContinue).not.toHaveBeenCalled()
    if (isOperator) {
      fireEvent.click(within(row).getByRole('button', { name: '继续保存' }))
      expect(props.onContinue).toHaveBeenCalledExactlyOnceWith(baseRun.id)
    } else {
      expect(within(row).getByText(hint)).toBeTruthy()
      expect(within(row).queryByRole('button', { name: '继续保存' })).toBeNull()
    }
  })

  it.each([
    { state: 'failed' as const, status: '解析未完成', hint: '处理失败，请经办人查看具体原因后处理' },
    { state: 'interrupted' as const, status: '解析已中断，原件已保留', hint: '处理已中断，请经办人查看具体原因后处理' },
  ])('解析 $state 保持失败或中断提示', ({ state, status, hint }) => {
    const { row, props } = panel({ state }, isOperator)
    expect(within(row).getByText(status)).toBeTruthy()
    expect(within(row).getByText(hint)).toBeTruthy()
    expect(within(row).queryByText(/后台正在处理/)).toBeNull()
    expect(within(row).queryByRole('button', { name: '继续保存' })).toBeNull()
    expect(props.onContinue).not.toHaveBeenCalled()
  })
})

it('旧排队回执不会按等候时间判失败或自动继续，更新只读取传入状态', () => {
  const { props, rerender } = panel({
    task_state: 'queued', created_at: '2000-01-01T00:00:00Z', updated_at: '2000-01-01T00:00:00Z',
  }, true)
  expect(screen.getAllByText('已排队，等待后台处理')).toHaveLength(2)
  expect(screen.queryByRole('button', { name: '继续保存' })).toBeNull()
  rerender(<UploadRunsPanel {...props} runs={[{ ...props.runs[0], task_state: 'interrupted' }]} />)
  expect(screen.getByText('任务处理已中断，解析结果已保留')).toBeTruthy()
  expect(screen.getByRole('button', { name: '继续保存' })).toBeTruthy()
  expect(props.onContinue).not.toHaveBeenCalled()
  expect(props.onRefresh).not.toHaveBeenCalled()
  expect(props.onInspect).not.toHaveBeenCalled()
  expect(props.onOpen).not.toHaveBeenCalled()
})

it('任务编号不遮盖后续处理失败，保留查看已保存任务入口', () => {
  const { row, props } = panel({ task_code: 'SYNTHETIC-SAVED', task_state: 'failed' })
  expect(within(row).getByText('任务处理失败，解析结果已保留')).toBeTruthy()
  expect(within(row).queryByText('任务已保存')).toBeNull()
  fireEvent.click(within(row).getByRole('button', { name: '查看任务' }))
  expect(props.onOpen).toHaveBeenCalledExactlyOnceWith('SYNTHETIC-SAVED')
  expect(props.onContinue).not.toHaveBeenCalled()
})

describe('统一后端状态', () => {
  it('类别未定不能重试保存同一份失败结果，明确指引重新选择类别', () => {
    const { row, props } = panel({ task_code: 'SYNTHETIC-UNRESOLVED', task_error_code: 'DOCUMENT_TYPE_UNRESOLVED',
      task_error: '请确认合同副本.pdf的文件类别后重新上传（DOCUMENT_TYPE_UNRESOLVED）',
      task_execution: { id: 'b'.repeat(32), job_id: 2, stage: 'submit', status: 'failed', attempts: 1, retryable: true },
    }, true)
    expect(within(row).queryByRole('button', { name: /重试保存|继续保存/ })).toBeNull()
    expect(within(row).queryByText('查看原因后重试，无需重复上传')).toBeNull()
    expect(within(row).getByText(/请在新建任务中重新上传材料/)).toBeTruthy()
    expect(within(row).getByText(/请确认合同副本.pdf的文件类别/)).toBeTruthy()
    expect(within(row).getByRole('button', { name: '查看任务' })).toBeTruthy()
    expect(props.onContinue).not.toHaveBeenCalled()
  })

  it.each(['parse', 'submit', 'review'] as const)('已有真实任务仍按服务端允许重试%s，保留查看入口', stage => {
    const { row, props } = panel({ task_code: 'SYNTHETIC-EARLY-TASK',
      ...(stage === 'parse' ? { execution: { id: baseRun.id, job_id: 1, stage,
        status: 'failed' as const, attempts: 1, retryable: true } }
        : { task_execution: { id: 'b'.repeat(32), job_id: 2, stage,
          status: 'failed' as const, attempts: 1, retryable: true } }),
    }, true)
    expect(within(row).getByRole('button', { name: '查看任务' })).toBeTruthy()
    const label = { parse: '重试解析', submit: '重试保存', review: '重试初审' }[stage]
    fireEvent.click(within(row).getByRole('button', { name: label }))
    expect(props.onContinue).toHaveBeenCalledExactlyOnceWith(baseRun.id)
    expect(props.onOpen).not.toHaveBeenCalled()
  })

  it.each(['parse', 'review'] as const)('失活投影：%s以当前执行说明覆盖旧处理中状态及旧错误', stage => {
    const execution = { id: baseRun.id, job_id: 1, stage, status: 'interrupted' as const,
      attempts: 1, retryable: false, recovery_pending: true, native_status: 'doing',
      last_heartbeat: '2026-10-29T00:00:00Z', detail: '后台执行进程已失活，等待后台恢复。' }
    const { row, props } = panel({ state: 'running', task_state: 'running',
      detail: '旧解析说明', task_error: '旧执行错误',
      ...(stage === 'parse' ? { execution } : { task_execution: execution }),
    }, true)
    expect(within(row).getByText(stage === 'parse' ? '解析已中断' : '初审已中断')).toBeTruthy()
    expect(within(row).getByText(execution.detail)).toBeTruthy()
    expect(within(row).queryByText(/后台正在处理|旧解析说明|旧执行错误/)).toBeNull()
    expect(within(row).queryByRole('button', { name: /重试解析|继续保存/ })).toBeNull()
    expect(props.onContinue).not.toHaveBeenCalled()
  })

  it('解析重试文案以execution为准，不被旧state误显示为继续保存', () => {
    const { row, props } = panel({ state: 'running', execution: {
      id: baseRun.id, job_id: 1, stage: 'parse', status: 'failed', attempts: 1, retryable: true,
    } }, true)
    fireEvent.click(within(row).getByRole('button', { name: '重试解析' }))
    expect(props.onContinue).toHaveBeenCalledExactlyOnceWith(baseRun.id)
  })

  it.each([
    { task_error: '隔离初审真实错误', task_error_code: 'REVIEW_ERROR', shown: '隔离初审真实错误' },
    { task_error: null, task_error_code: 'REVIEW_ERROR', shown: 'REVIEW_ERROR' },
  ])('统一错误原因：任务阶段使用自己的原因：$shown', ({ task_error, task_error_code, shown }) => {
    const { row } = panel({ task_code: 'SYNTHETIC-SAVED', detail: '旧解析说明', task_error, task_error_code,
      task_execution: { id: 'b'.repeat(32), job_id: 2, stage: 'review', status: 'failed', attempts: 3, retryable: true },
    }, true)
    expect(within(row).getByText(shown)).toBeTruthy()
    expect(within(row).queryByText('旧解析说明')).toBeNull()
  })

  it('已有任务编号仍展示队列阶段，服务端不允许重试时不提供继续保存', () => {
    const { row, props } = panel({ task_code: 'SYNTHETIC-SAVED', task_state: 'completed', task_execution: {
      id: baseRun.id, job_id: 1, stage: 'review', status: 'running', attempts: 1, retryable: false,
    } }, true)
    expect(within(row).getByText('初审进行中')).toBeTruthy()
    expect(within(row).queryByText('任务已保存')).toBeNull()
    expect(within(row).getByRole('button', { name: '查看任务' })).toBeTruthy()
    expect(props.onContinue).not.toHaveBeenCalled()
  })

  it.each(['failed', 'interrupted'] as const)('解析%s按获准重试使用原批次，不重新上传', state => {
    const { row, props } = panel({ state, detail: '隔离解析失败原因', execution: {
      id: baseRun.id, job_id: 1, stage: 'parse', status: state, attempts: 3, retryable: true,
    } }, true)
    expect(within(row).getByText('隔离解析失败原因')).toBeTruthy()
    fireEvent.click(within(row).getByRole('button', { name: '重试解析' }))
    expect(props.onContinue).toHaveBeenCalledExactlyOnceWith(baseRun.id)
  })

  it('统一后端状态：中断但服务端禁止重试时没有假恢复按钮', () => {
    const { row, props } = panel({ state: 'interrupted', execution: {
      id: baseRun.id, job_id: 1, stage: 'parse', status: 'interrupted', attempts: 1, retryable: false,
    } }, true)
    expect(within(row).getByText('解析已中断')).toBeTruthy()
    expect(within(row).queryByRole('button', { name: /重试解析|继续保存/ })).toBeNull()
    expect(props.onContinue).not.toHaveBeenCalled()
  })

  it.each([false, true])('继续保存遵从服务端retryable=%s', retryable => {
    const { row } = panel({ execution: {
      id: baseRun.id, job_id: 1, stage: 'submit', status: 'failed', attempts: 3, retryable,
    } }, true)
    expect(within(row).getByText('保存任务失败')).toBeTruthy()
    expect(Boolean(within(row).queryByRole('button', { name: '继续保存' }))).toBe(retryable)
  })

  it('查询失败不把上次运行中的快照继续显示为当前状态', () => {
    const { props, rerender } = panel({ state: 'running' })
    rerender(<UploadRunsPanel {...props} failed />)
    expect(screen.getByText('上传处理记录加载失败')).toBeTruthy()
    expect(screen.queryByText('隔离状态测试.pdf')).toBeNull()
    expect(screen.queryByText(/后台正在处理/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '重新加载处理记录' }))
    expect(props.onRefresh).toHaveBeenCalledTimes(1)
    expect(props.onContinue).not.toHaveBeenCalled()
  })
})
