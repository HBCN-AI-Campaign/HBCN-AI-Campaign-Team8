import type { ParseRunStatus } from '@/types'

export function parsingProgressText(run: ParseRunStatus): string {
  if (run.state === 'queued') return '材料已进入解析队列，正在等待处理'
  const progress = run.progress
  const stage = progress?.stage === 'ocr' || progress?.stage === 'ocr_region'
    ? '正在识别文字'
    : progress?.stage === 'vision' || progress?.stage === 'vision_region' || progress?.stage === 'vision_correction'
      ? '正在核对原件内容'
      : progress?.stage === 'structure' ? '正在整理表格和跨页内容'
        : progress?.stage === 'mapping' ? '正在整理业务字段' : '正在准备解析'
  const location = progress?.page ? ` · 第 ${progress.page}${progress.total_pages ? `/${progress.total_pages}` : ''} 页` : ''
  return `${stage}${progress?.filename ? ` · ${progress.filename}` : ''}${location}`
}
