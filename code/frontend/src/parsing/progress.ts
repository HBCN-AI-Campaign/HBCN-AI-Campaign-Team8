import type { ParseRunStatus } from '@/types'

export function uploadExecutionState(run: ParseRunStatus) {
  return run.task_execution?.status ?? run.execution?.status ?? run.task_state ?? run.state
}

export function parseRunErrorText(run: ParseRunStatus): string {
  const text = (value: unknown) => typeof value === 'string' ? value.trim() : ''
  if (run.task_execution) return text(run.task_execution.detail) || text(run.task_error) || text(run.task_error_code)
  return text(run.execution?.detail) || text(run.task_error) || text(run.detail) || text(run.error_detail)
    || (typeof run.error_detail === 'object' && run.error_detail ? text(run.error_detail.message) : '')
    || (run.error !== 'PARSING_FAILED' ? text(run.error) : '')
}

export function parsingProgressText(run: ParseRunStatus): string {
  if (run.state === 'queued') return '材料已进入解析队列，正在等待处理'
  const executionProgress = run.execution?.progress
  if (run.state === 'running' && executionProgress) {
    const materials = [...new Set(executionProgress.active?.flatMap(item => item.materials ?? []) ?? [])]
    const files = executionProgress.total != null && executionProgress.completed != null
      ? executionProgress.phase === 'field_resolution_groups'
        ? ` · 已完成 ${executionProgress.completed}/${executionProgress.total} 组字段整理`
        : ` · 已处理 ${executionProgress.completed}/${executionProgress.total} 份文件` : ''
    return `${executionProgress.label}${materials.length ? ` · ${materials.join('、')}` : ''}${files}`
  }
  const progress = run.progress
  const stage = progress?.stage === 'ocr' || progress?.stage === 'ocr_region'
    ? '正在识别文字'
    : progress?.stage === 'vision' || progress?.stage === 'vision_region' || progress?.stage === 'vision_correction'
      ? '正在核对原件内容'
      : progress?.stage === 'structure' ? '正在整理表格和跨页内容'
        : progress?.stage === 'terms' ? '正在提取授信条款'
          : progress?.stage === 'invoice_items' ? '正在提取货品明细'
        : progress?.stage === 'mapping' ? '正在整理业务字段'
          : progress?.stage === 'classification' ? '正在识别文件类别' : '正在准备解析'
  const location = progress?.page ? ` · 第 ${progress.page}${progress.total_pages ? `/${progress.total_pages}` : ''} 页` : ''
  return `${stage}${progress?.filename ? ` · ${progress.filename}` : ''}${location}`
}
