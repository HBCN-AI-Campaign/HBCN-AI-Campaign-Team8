import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { MessageInstance } from 'antd/es/message/interface'
import { bindMessage } from '@/api'

const { capture } = vi.hoisted(() => ({ capture: { fail: undefined as undefined | ((error: unknown) => Promise<never>) } }))
vi.mock('axios', () => ({ default: { create: () => ({ interceptors: {
  request: { use: vi.fn() },
  response: { use: (_success: unknown, fail: typeof capture.fail) => { capture.fail = fail } },
} }) } }))

describe('任务接口错误提示', () => {
  const errorMessage = vi.fn()
  beforeEach(() => { errorMessage.mockClear(); bindMessage({ error: errorMessage } as unknown as MessageInstance) })

  it.each([
    [503, { code: 'TASK_AMOUNT_STORAGE_PRECISION', message: '数据库金额精度发生变化，任务未保存' }, '数据库金额精度发生变化，任务未保存'],
    [422, [{ loc: ['body', 'drawdown_amount'], msg: '金额最多两位小数' }], '金额最多两位小数'],
    [403, '没有权限', '没有权限'],
    [422, [{ msg: '材料版本无效' }, { msg: '缺少解析回执' }], '材料版本无效；缺少解析回执'],
    [500, { unexpected: '不是可展示的错误消息' }, '请求失败，请稍后重试'],
  ])('将%s错误显示为文字并继续拒绝请求', async (status, detail, text) => {
    const failure = { response: { status, data: { detail } } }
    await expect(capture.fail!(failure)).rejects.toBe(failure)
    expect(errorMessage).toHaveBeenCalledWith(text)
  })
})
