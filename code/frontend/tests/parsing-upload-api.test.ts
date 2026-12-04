import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, bindMessage } from '@/api'
import type { MessageInstance } from 'antd/es/message/interface'
import { summarizeFieldResolution } from '@/views/task-object/fieldResolution'
import { useAuthStore } from '@/stores/auth'

const { transport } = vi.hoisted(() => ({ transport: {
  post: vi.fn().mockResolvedValue({ data: { run_id: 'a'.repeat(32) } }),
  patch: vi.fn().mockResolvedValue({ data: {} }),
  get: vi.fn().mockResolvedValue({ data: { state: 'completed', result: { documents: [] } } }),
} }))
vi.mock('axios', () => ({ default: { create: () => ({ ...transport, interceptors: {
  request: { use: vi.fn() }, response: { use: vi.fn() },
} }) } }))

describe('解析上传类别元数据', () => {
  it('submits selected rules and independent switch values with upload', async () => {
    await api.submitTaskFiles([new File(['synthetic'], 'guarantee.pdf')], 'a'.repeat(32), {
      customer_no: 'TEST', customer_name_zh: '测试', customer_name_en: 'Test', association_confirmation_required: false,
      rule_set_id: 'guarantee_personal', assistant_fill_enabled: true, privacy_enabled: false,
    })
    const form = transport.post.mock.lastCall![1] as FormData
    expect(form.get('rule_set_id')).toBe('guarantee_personal')
    expect(form.get('assistant_fill_enabled')).toBe('true')
    expect(form.get('privacy_enabled')).toBe('false')
  })
  beforeEach(() => {
    bindMessage({ error: vi.fn() } as unknown as MessageInstance)
    transport.post.mockResolvedValue({ data: { run_id: 'a'.repeat(32) } })
    transport.patch.mockResolvedValue({ data: {} })
    transport.get.mockResolvedValue({ data: { state: 'completed', result: { documents: [] } } })
  })

  it.each(['failed', 'interrupted'])('统一错误原因：%s接受结构化诊断，保留真实错误不误报trim异常', async state => {
    transport.get.mockResolvedValue({ data: { state, error: 'EXECUTION_FAILED',
      error_detail: { message: '隔离服务端失败原因', exception_type: 'RuntimeError' },
    } })
    await expect(api.resumeParseRun('a'.repeat(32))).rejects.toThrow('隔离服务端失败原因')
  })

  it('自动入口只提交一次后台建单标记，202后不在浏览器轮询或建单', async () => {
    transport.post.mockClear(); transport.get.mockClear()
    const file = new File(['isolated bytes'], 'synthetic.pdf')
    await api.submitTaskFiles([file])
    expect(transport.post).toHaveBeenCalledTimes(1)
    const [path, form] = transport.post.mock.lastCall! as unknown as [string, FormData]
    expect(path).toBe('/api/parsing/runs')
    expect(form.getAll('files')).toEqual([file])
    expect(form.get('create_task')).toBe('true')
    expect(transport.get).not.toHaveBeenCalled()
  })

  it('初次上传按原始文件顺序传递可选类别，不改文件名或省略自动项', async () => {
    const files = [new File(['contract'], 'same.pdf'), new File(['drawdown'], 'same.pdf')]
    const choices = [{ type_code: 'COMMERCIAL_CONTRACT', reason: '销售合同标题' }, { type_code: null, reason: '' }]
    await api.submitTaskFiles(files, 'b'.repeat(32), undefined, choices)
    const form = transport.post.mock.lastCall![1] as FormData
    expect(form.getAll('files')).toEqual(files)
    expect(JSON.parse(String(form.get('document_types')))).toEqual(choices)
    expect(form.get('create_task')).toBe('true')
  })

  it('自动入口透传同一受理编号和真实任务号，不自行推断解析已完成', async () => {
    const uploadId = 'b'.repeat(32)
    transport.post.mockResolvedValue({ data: { run_id: uploadId, task_code: '2031-0001', state: 'queued' } })
    transport.get.mockClear()
    const accepted = await api.submitTaskFiles([new File(['synthetic'], 'isolated.pdf')], uploadId)
    expect((transport.post.mock.lastCall![1] as FormData).get('upload_id')).toBe(uploadId)
    expect(accepted).toEqual({ run_id: uploadId, task_code: '2031-0001', state: 'queued' })
    expect(transport.get).not.toHaveBeenCalled()
  })

  it('旧解析和补件入口不携带自动建单标记', async () => {
    await api.startParseRun([new File(['synthetic'], 'supplement.pdf')])
    const form = transport.post.mock.lastCall![1] as FormData
    expect(form.has('create_task')).toBe(false)
  })

  it('恢复只请求既有服务端处理记录，不重新上传材料', async () => {
    transport.post.mockClear(); transport.get.mockClear()
    await api.listParseRuns()
    await api.continueParseTask('a'.repeat(32))
    expect(transport.get).toHaveBeenCalledWith('/api/parsing/runs', { silentError: undefined })
    expect(transport.post).toHaveBeenCalledExactlyOnceWith(`/api/parsing/runs/${'a'.repeat(32)}/task`, {}, { timeout: 20000 })
  })

  it('账号切换后停止旧解析等待，不用新账号继续轮询旧记录', async () => {
    const original = useAuthStore.getState().token
    useAuthStore.setState({ token: 'synthetic-one' })
    let finish!: (value: { data: unknown }) => void
    transport.get.mockReturnValueOnce(new Promise(resolve => { finish = resolve }))
    const progress = vi.fn()
    const waiting = api.resumeParseRun('a'.repeat(32), progress)
    useAuthStore.setState({ token: 'synthetic-two' })
    finish({ data: { state: 'completed', result: { documents: [] } } })
    await expect(waiting).rejects.toMatchObject({ code: 'ERR_CANCELED' })
    expect(progress).not.toHaveBeenCalled()
    useAuthStore.setState({ token: original })
  })

  it('现有刷新固定走自动主链并不设置业务执行截止，不传人工AI开关', async () => {
    transport.post.mockResolvedValue({ data: { task: {}, changed: false, status: 'noop' } })
    await api.refreshParsing('TASK-1')
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/TASK-1/refresh-parsing', {}, {
      params: {}, timeout: 0,
    })
  })
  it('单文档补全仅传任务document.id，默认全量不带document_id', async () => {
    transport.post.mockResolvedValue({ data: { task: {}, changed: false, status: 'noop' } })
    await api.refreshParsing('2026-0006', { documentId: 40 })
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/2026-0006/refresh-parsing', {}, {
      params: { document_id: 40 }, timeout: 0,
    })
    await api.refreshParsing('2026-0006')
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/2026-0006/refresh-parsing', {}, {
      params: {}, timeout: 0,
    })
  })
  it('创建、更正、核实与既有启动均使用等待业务处理完成而不设置时间截止', async () => {
    await api.createTask({} as Parameters<typeof api.createTask>[0])
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks', {}, { timeout: 0 })
    await api.updateDocFields('TASK-1', 40, [])
    expect(transport.patch).toHaveBeenLastCalledWith('/api/tasks/TASK-1/documents/40/fields', { updates: [] }, { timeout: 0 })
    await api.verifyDocumentFields('TASK-1', 40, [])
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/TASK-1/documents/40/field-verifications', [], { timeout: 0 })
    await api.runBusinessReview('TASK-1')
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/TASK-1/business-review/run', {}, { timeout: 0 })
    const supplement = { note: '', input_digest: 'current', documents: [], field_updates: [] }
    await api.supplementTask('TASK-1', supplement)
    expect(transport.post).toHaveBeenLastCalledWith('/api/tasks/TASK-1/supplement', supplement, { timeout: 0 })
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
