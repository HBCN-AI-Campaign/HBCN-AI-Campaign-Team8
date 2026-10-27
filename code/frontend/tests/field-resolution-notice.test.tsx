import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import FieldResolutionNotice from '@/views/task-object/FieldResolutionNotice'
import { summarizeFieldResolution } from '@/views/task-object/fieldResolution'

describe('字段 AI 技术结果反馈', () => {
  it('HTTP200且110条错误、7条轨迹时明确全部失败，并列出失败字段', () => {
    const summary = summarizeFieldResolution({ field_resolution: {
      errors: Array.from({ length: 110 }, (_, i) => ({ id: `D1:field${i}`, code: 'SDK_FIELD_RESOLUTION_ITEM_ERROR' })),
      model_trace: Array.from({ length: 7 }, () => ({ event: 'assistant_result', answer: null })),
    }, task: { documents: [] } })
    const view = render(<FieldResolutionNotice summary={summary} />)
    expect(summary.outcome).toBe('failure')
    expect(view.container.querySelector('.ant-alert-error')).toBeTruthy()
    expect(screen.getByText(/110 条错误，未形成可用 AI 字段值/)).toBeTruthy()
    expect(screen.getByText(/执行轨迹：7 条/)).toBeTruthy()
    fireEvent.click(screen.getByText('未完成处理的字段 / 单据及技术原因'))
    expect(screen.getByText('D1:field0 · SDK_FIELD_RESOLUTION_ITEM_ERROR')).toBeTruthy()
    expect(screen.queryByText(/已补全/)).toBeNull()
  })
  it('旧AI值被本轮错误回显不能算作成功，混合结果则显示部分失败', () => {
    const task = { documents: [{ doc_code: 'D1', fields: { _parsing: { source_doc_code: 'SOURCE' } },
      field_decisions: { amount: { value_origin: 'ai', value: 'old' } } }] }
    const errors = [{ id: 'SOURCE:amount', code: 'SDK_FIELD_RESOLUTION_ITEM_ERROR' }]
    expect(summarizeFieldResolution({ task, field_resolution: { errors } }).outcome).toBe('failure')
    task.documents[0].field_decisions = { ...task.documents[0].field_decisions,
      currency: { value_origin: 'ai', value: 'CNY' } } as typeof task.documents[0]['field_decisions']
    const summary = summarizeFieldResolution({ task, field_resolution: { errors } })
    const view = render(<FieldResolutionNotice summary={summary} />)
    expect(summary.resolvedCount).toBe(1)
    expect(view.container.querySelector('.ant-alert-warning')).toBeTruthy()
    expect(screen.getByText(/AI 部分处理失败/)).toBeTruthy()
  })
  it('无错误且AI返回null也属于有效技术结果，不加字段语义门禁', () => {
    const summary = summarizeFieldResolution({ field_resolution: { errors: [], model_trace: [] }, task: {
      documents: [{ doc_code: 'D1', field_decisions: { amount: { value_origin: 'ai', value: null } } }],
    } })
    const view = render(<FieldResolutionNotice summary={summary} />)
    expect(summary.outcome).toBe('success')
    expect(view.container.querySelector('.ant-alert-success')).toBeTruthy()
  })
  it('缺少处理诊断与AI结果时不确认成功', () => {
    expect(summarizeFieldResolution({ task: { documents: [] } }).outcome).toBe('failure')
    expect(summarizeFieldResolution({ task: { documents: [{ doc_code: 'D1',
      field_decisions: { amount: { value_origin: 'ai', value: 'old' } } }] } }).outcome).toBe('failure')
  })
})
