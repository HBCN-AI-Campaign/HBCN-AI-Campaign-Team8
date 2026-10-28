import { beforeEach, describe, expect, it, vi } from 'vitest'
import { bindMessage } from '@/api'
import type { MessageInstance } from 'antd/es/message/interface'
import { useAuthStore } from '@/stores/auth'

// 捕获 api.ts 注册的响应错误处理函数，直接喂给它各类错误
const { handlers, transport } = vi.hoisted(() => ({
  handlers: { rejected: undefined as ((error: unknown) => unknown) | undefined },
  transport: { get: vi.fn(), post: vi.fn() },
}))

vi.mock('axios', () => ({
  default: {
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

  it('取消错误以外的真失败仍然提示，且不改变原有文案', async () => {
    await expect(handlers.rejected!({ response: { status: 500 } })).rejects.toBeTruthy()
    expect(error).toHaveBeenCalledWith('请求失败，请稍后重试')
  })

  it('401 仍按登录过期处理', async () => {
    await expect(handlers.rejected!({ response: { status: 401 } })).rejects.toBeTruthy()
    expect(error).toHaveBeenCalledWith('登录已过期，请重新登录')
  })

  it('网络错误（无 response 但不是取消）仍提示失败', async () => {
    await expect(handlers.rejected!({ message: 'Network Error' })).rejects.toBeTruthy()
    expect(error).toHaveBeenCalledWith('请求失败，请稍后重试')
  })

  it('旧登录会话迟到的401不退出新账号，也不向新账号弹错误', async () => {
    useAuthStore.setState({ token: 'synthetic-new-session' })
    await expect(handlers.rejected!({ response: { status: 401 }, config: { sessionToken: 'synthetic-old-session' } })).rejects.toBeTruthy()
    expect(useAuthStore.getState().token).toBe('synthetic-new-session')
    expect(error).not.toHaveBeenCalled()
  })
})
