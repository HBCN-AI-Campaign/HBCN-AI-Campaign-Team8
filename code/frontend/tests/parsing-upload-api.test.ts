import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, bindMessage } from '@/api'
import type { MessageInstance } from 'antd/es/message/interface'
import { summarizeFieldResolution } from '@/views/task-object/fieldResolution'

const { transport } = vi.hoisted(() => ({ transport: {
  post: vi.fn().mockResolvedValue({ data: { run_id: 'a'.repeat(32) } }),
  get: vi.fn().mockResolvedValue({ data: { state: 'completed', result: { documents: [] } } }),
} }))
vi.mock('axios', () => ({ default: { create: () => ({ ...transport, interceptors: {
  request: { use: vi.fn() }, response: { use: vi.fn() },
} }) } }))

describe('解析上传类别元数据', () => {
  beforeEach(() => {
    bindMessage({ error: vi.fn() } as unknown as MessageInstance)
    transport.post.mockResolvedValue({ data: { run_id: 'a'.repeat(32) } })
    transport.get.mockResolvedValue({ data: { state: 'completed', result: { documents: [] } } })
  })

  it('AI补全字段显式携带 resolve_with_ai，普通刷新不携带该参数', async () => {
    transport.post.mockResolvedValue({ data: { task: {}, changed: false, status: 'noop' } })
    await api.refreshParsing('TASK-1')
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/TASK-1/refresh-parsing', {}, undefined)
    await api.refreshParsing('TASK-1', { resolveWithAi: true })
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/TASK-1/refresh-parsing', {}, {
      params: { resolve_with_ai: true }, timeout: 360000,
    })
  })
  it('单文档补全仅传任务document.id，默认全量不带document_id', async () => {
    transport.post.mockResolvedValue({ data: { task: {}, changed: false, status: 'noop' } })
    await api.refreshParsing('2026-0006', { resolveWithAi: true, documentId: 40 })
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/2026-0006/refresh-parsing', {}, {
      params: { resolve_with_ai: true, document_id: 40 }, timeout: 360000,
    })
    await api.refreshParsing('2026-0006', { resolveWithAi: true })
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/2026-0006/refresh-parsing', {}, {
      params: { resolve_with_ai: true }, timeout: 360000,
    })
  })
  it('同名文件按原顺序以multipart上传，类别由单独表单字段承载', async () => {
    const files = [new File(['first'], 'same.pdf'), new File(['second'], 'same.pdf')]
    const choices = [{ type_code: 'COMMERCIAL_CONTRACT', reason: '销售合同' }, { type_code: null, reason: '' }]
    transport.get.mockResolvedValue({ data: { state: 'completed', result: { documents: [
      { source_filename: 'same.pdf', type_code: 'COMMERCIAL_CONTRACT', classification: {
        method: 'operator_selected', type_code: 'COMMERCIAL_CONTRACT', reason: '销售合同', selected_by: 7, selected_at: 'server time',
      } }, { source_filename: 'same.pdf', type_code: 'UNKNOWN' },
    ] } } })
    await api.parseFiles(files, undefined, undefined, choices)
    const [path, form] = transport.post.mock.lastCall! as unknown as [string, FormData]
    expect(path).toBe('/api/parsing/runs')
    expect(form.getAll('files')).toEqual(files)
    expect(JSON.parse(String(form.get('document_types')))).toEqual(choices)
    expect(transport.get).toHaveBeenCalledWith('/api/parsing/runs/' + 'a'.repeat(32))
  })
  it('旧服务忽略类别或结果顺序不符时拒绝沿用错误解析', async () => {
    const file = new File(['contract'], '合同.pdf')
    const selection = [{ type_code: 'COMMERCIAL_CONTRACT', reason: '销售合同' }]
    for (const doc of [
      { source_filename: '合同.pdf', type_code: 'COMMERCIAL_CONTRACT' },
      { source_filename: '合同.pdf', type_code: 'UNKNOWN' },
      { source_filename: '合同.pdf', type_code: 'COMMERCIAL_CONTRACT', classification: { method: 'automatic', type_code: 'COMMERCIAL_CONTRACT' } },
      { source_filename: '合同.pdf', type_code: 'COMMERCIAL_CONTRACT', classification: { method: 'operator_selected', type_code: 'WAYBILL' } },
      { source_filename: 'other.pdf', type_code: 'COMMERCIAL_CONTRACT', classification: { method: 'operator_selected', type_code: 'COMMERCIAL_CONTRACT', reason: '销售合同' } },
    ]) {
      transport.get.mockResolvedValue({ data: { state: 'completed', result: { documents: [doc] } } })
      await expect(api.parseFiles([file], undefined, undefined, selection)).rejects.toThrow('服务器未按本次文件类别选择完成识别')
    }
  })

  it('拒绝遗漏的文件和同名文件中被交换的类别，不按文件名查找代替顺序', async () => {
    const files = [new File(['first'], 'same.pdf'), new File(['second'], 'same.pdf')]
    const choices = [{ type_code: 'COMMERCIAL_CONTRACT', reason: '第一份' }, { type_code: 'WAYBILL', reason: '第二份' }]
    const documents = choices.map(choice => ({ source_filename: 'same.pdf', type_code: choice.type_code,
      classification: { method: 'operator_selected', type_code: choice.type_code } }))
    for (const returned of [[], [documents[0]], [...documents].reverse()]) {
      transport.get.mockResolvedValue({ data: { state: 'completed', result: { documents: returned } } })
      await expect(api.parseFiles(files, undefined, undefined, choices)).rejects.toThrow('服务器未按本次文件类别选择完成识别')
    }
    transport.get.mockResolvedValue({ data: { state: 'completed', result: { documents } } })
    await expect(api.parseFiles(files, undefined, undefined, choices)).resolves.toEqual({ documents })
  })

  it.each([undefined, [{ type_code: null, reason: '' }]])('无本次类型选择时允许自动分类：%j', async choices => {
    const result = { documents: [{ source_filename: 'auto.pdf', type_code: 'WAYBILL' }] }
    transport.get.mockResolvedValue({ data: { state: 'completed', result } })
    await expect(api.parseFiles([new File(['auto'], 'auto.pdf')], undefined, undefined, choices)).resolves.toEqual(result)
  })

  it('按实际 AI 落值和 errors 区分成功、部分失败、全部失败，不把 HTTP 200 当成功', () => {
    const task = { documents: [{ doc_code: 'D1', field_decisions: {
      amount: { value: '12.3', value_origin: 'ai' },
    } }] }
    expect(summarizeFieldResolution({ task, field_resolution: { errors: [] } }).outcome).toBe('success')
    expect(summarizeFieldResolution({ task, field_resolution: { errors: [{ id: 'D1:currency' }] } }).outcome).toBe('partial_failure')
    expect(summarizeFieldResolution({ task: { documents: [{ doc_code: 'D1', field_decisions: {} }] },
      field_resolution: { errors: [{ id: 'D1:amount' }] } }).outcome).toBe('failure')
    expect(summarizeFieldResolution({ task: { documents: [{ doc_code: 'D1', field_decisions: {} }] },
      field_resolution: { model_trace: [], errors: [{ id: 'D1:amount' }] } }).message).toContain('未形成可用 AI 字段值')
  })
})
