import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, bindMessage } from '@/api'
import type { MessageInstance } from 'antd/es/message/interface'
import { useAuthStore } from '@/stores/auth'

// 捕获 api.ts 注册的响应错误处理函数，直接喂给它各类错误
const { handlers, transport } = vi.hoisted(() => ({
  handlers: { rejected: undefined as ((error: unknown) => unknown) | undefined },
  transport: { get: vi.fn(), post: vi.fn() },
}))

vi.mock('axios', () => ({
  default: {
    isAxiosError: (value: unknown) => Boolean(value && typeof value === 'object' && 'isAxiosError' in value && value.isAxiosError === true),
    create: () => ({
      ...transport,
      interceptors: {
        request: { use: vi.fn() },
        response: {
          use: (_fulfilled: unknown, rejected: (error: unknown) => unknown) => {
            handlers.rejected = rejected
          },
        },
      },
    }),
  },
}))

describe('取消的请求不再被当成失败', () => {
  const error = vi.fn()

  beforeEach(() => {
    bindMessage({ error } as unknown as MessageInstance)
    error.mockClear()
  })

  it('离开页面/超时主动取消时静默拒绝，不弹“请求失败”', async () => {
    // axios 取消请求抛出的错误：有 code/name，但没有 response
    await expect(handlers.rejected!({ code: 'ERR_CANCELED', name: 'CanceledError' })).rejects.toBeTruthy()
    expect(error).not.toHaveBeenCalled()
  })

  it('取消错误以外的真失败仍然提示实际HTTP状态', async () => {
    await expect(handlers.rejected!({ isAxiosError: true, response: { status: 500 } })).rejects.toBeTruthy()
    expect(error).toHaveBeenCalledWith('请求未完成（HTTP 500），请刷新状态后再操作。')
  })

  it('401 仍按登录过期处理', async () => {
    await expect(handlers.rejected!({ response: { status: 401 } })).rejects.toBeTruthy()
    expect(error).toHaveBeenCalledWith('登录已过期，请重新登录')
  })

  it('网络错误（无 response 但不是取消）仍提示失败', async () => {
    await expect(handlers.rejected!({ isAxiosError: true, message: 'Network Error' })).rejects.toBeTruthy()
    expect(error).toHaveBeenCalledWith('无法连接服务器，尚不能确认操作结果；请检查网络并刷新状态。')
  })

  it('结构化服务端原因原样提示，不显示对象或丢失具体原因', async () => {
    const failure = { isAxiosError: true, response: { status: 409,
      data: { detail: { message: '材料版本已更新，请刷新后核对' } } } }
    await expect(handlers.rejected!(failure)).rejects.toBe(failure)
    expect(error).toHaveBeenCalledWith('材料版本已更新，请刷新后核对')
  })

  it('只读轮询的静默失败仍拒绝请求，由页面展示状态，不重复弹窗', async () => {
    const failure = { isAxiosError: true, config: { silentError: true }, response: { status: 503 } }
    await expect(handlers.rejected!(failure)).rejects.toBe(failure)
    expect(error).not.toHaveBeenCalled()
  })

  it('旧登录会话迟到的401不退出新账号，也不向新账号弹错误', async () => {
    useAuthStore.setState({ token: 'synthetic-new-session' })
    await expect(handlers.rejected!({ response: { status: 401 }, config: { sessionToken: 'synthetic-old-session' } })).rejects.toBeTruthy()
    expect(useAuthStore.getState().token).toBe('synthetic-new-session')
    expect(error).not.toHaveBeenCalled()
  })

  it('过程报告保留长读取策略并传递可取消信号，取消不触发业务重跑', async () => {
    const controller = new AbortController()
    const report = new Blob(['isolated report'])
    transport.get.mockResolvedValueOnce({ data: report })
    expect(await api.downloadBusinessReviewProcessReport('A', { silent: true, signal: controller.signal })).toBe(report)
    expect(transport.get).toHaveBeenLastCalledWith('/api/tasks/A/business-review/process-report', {
      responseType: 'blob', silentError: true, timeout: 0, signal: controller.signal,
    })
    expect(transport.post).not.toHaveBeenCalled()
  })
})
