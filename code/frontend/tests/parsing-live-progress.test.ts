import { describe, expect, it } from 'vitest'
import { parsingProgressText } from '@/parsing/progress'
import type { ParseRunStatus } from '@/types'

describe('真实解析进度文案', () => {
  it('字段整理计数不误称已处理文件', () => {
    const run = {state:'running',execution:{progress:{phase:'field_resolution_groups',
      label:'正在核对并整理识别字段',total:7,completed:2,active:[]}}} as unknown as ParseRunStatus
    expect(parsingProgressText(run)).toBe('正在核对并整理识别字段 · 已完成 2/7 组字段整理')
  })
  it('显示实际文件、正在处理页和文件完成数，不把页码当作完成数', () => {
    const run = {
      id: 'synthetic', state: 'running',
      execution: { status: 'running', stage: 'parse', progress: {
        phase: 'terms', label: '正在提取授信条款 · 正在处理第 2/8 页',
        started_at: '2026-11-06T00:00:00Z', updated_at: '2026-11-06T00:01:00Z',
        total: 7, completed: 1,
        active: [{ id: '2', label: '正在提取授信条款', materials: ['授信函.pdf'] }],
      } },
    } as ParseRunStatus
    expect(parsingProgressText(run)).toBe('正在提取授信条款 · 正在处理第 2/8 页 · 授信函.pdf · 已处理 1/7 份文件')
  })

  it('旧版条款和货品回调也显示具体阶段', () => {
    for (const [stage, label] of [['terms', '正在提取授信条款'], ['invoice_items', '正在提取货品明细']]) {
      const run = { state: 'running', progress: { stage, filename: '合同.pdf', page: 3 } } as ParseRunStatus
      expect(parsingProgressText(run)).toBe(`${label} · 合同.pdf · 第 3 页`)
    }
  })
})
