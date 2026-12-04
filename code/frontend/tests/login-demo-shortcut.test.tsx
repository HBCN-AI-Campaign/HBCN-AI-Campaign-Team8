import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { App } from 'antd'
import { afterEach, describe, expect, it, vi } from 'vitest'
import LoginView from '@/views/LoginView'

const { login, setAuth } = vi.hoisted(() => ({ login: vi.fn(), setAuth: vi.fn() }))
vi.mock('@/deployment', () => ({ appBase: '/', appPath: (path: string) => path }))
vi.mock('@/api', () => ({ api: { login } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (select: (state: unknown) => unknown) => select({ setAuth }) }))

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.clearAllMocks() })

describe('demo role quick login', () => {
  it.each([
    ['operator', '经办人 Maker', 'demo-operator', 'demo-only-op'],
    ['reviewer', '复核人 Checker', 'demo-reviewer', 'demo-only-reviewer'],
  ])('prefills the configured %s role then obtains the ordinary login token', async (role, label, username, password) => {
    vi.stubEnv('VITE_DEMO_LOGIN_SHORTCUTS', 'true')
    const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ username, password }) })
    vi.stubGlobal('fetch', fetcher)
    login.mockResolvedValue({ access_token: 'fixture-token', role, display_name: '已分配角色', user_id: 7 })
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    fireEvent.click(screen.getAllByRole('button', { name: label })[0])
    await waitFor(() => expect(login).toHaveBeenCalledExactlyOnceWith(username, password, expect.any(AbortSignal)))
    expect((screen.getByPlaceholderText(/^用户名/) as HTMLInputElement).value).toBe(username)
    expect((screen.getByPlaceholderText('密码') as HTMLInputElement).value).toBe(password)
    expect(fetcher).toHaveBeenCalledWith('/api/auth/demo-prefill', expect.objectContaining({ method: 'POST', cache: 'no-store', body: JSON.stringify({ role }) }))
  })
})
