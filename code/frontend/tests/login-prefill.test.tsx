import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { App } from 'antd'
import { afterEach, describe, expect, it, vi } from 'vitest'
import LoginView from '@/views/LoginView'

const { login, setAuth } = vi.hoisted(() => ({ login: vi.fn(), setAuth: vi.fn() }))
vi.mock('@/deployment', () => ({ appBase: '/trial/', appPath: (path: string) => `/trial${path}` }))
vi.mock('@/api', () => ({ api: { login } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (select: (state: unknown) => unknown) => select({ setAuth }) }))
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

describe('explicitly shared trial login preset', () => {
  it('fills only the public preset and still authenticates through the real login API', async () => {
    const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ username: 'trial-fixture', password: 'synthetic-fixture-only' }) })
    vi.stubGlobal('fetch', fetcher)
    login.mockResolvedValue({ access_token: 'fixture-token', role: 'reviewer', display_name: '试用审核' })
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    await waitFor(() => expect((screen.getByPlaceholderText('用户名') as HTMLInputElement).value).toBe('trial-fixture'))
    expect((screen.getByPlaceholderText('密码') as HTMLInputElement).value).toBe('synthetic-fixture-only')
    expect(fetcher.mock.calls[0][0]).toBe('/trial/login-prefill.json')
    expect(screen.getByText(/该账号由所有访问者共用/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /登\s*录/ }))
    await waitFor(() => expect(login).toHaveBeenCalledWith('trial-fixture', 'synthetic-fixture-only'))
    expect(setAuth).toHaveBeenCalledWith('fixture-token', 'reviewer', '试用审核')
  })

  it('keeps manual login usable when no public preset is configured', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }))
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    fireEvent.change(screen.getByPlaceholderText('用户名'), { target: { value: 'own-account' } })
    expect((screen.getByPlaceholderText('用户名') as HTMLInputElement).value).toBe('own-account')
    expect((screen.getByPlaceholderText('密码') as HTMLInputElement).value).toBe('')
  })

  it('prefills the first shared account and lets the visitor switch role by tag', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        accounts: [
          { label: '业务经办人 operator', username: 'trial-op', password: 'op-secret' },
          { label: '审核人员 reviewer', username: 'trial-rv', password: 'rv-secret' },
        ],
      }),
    }))
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    await waitFor(() => expect((screen.getByPlaceholderText('用户名') as HTMLInputElement).value).toBe('trial-op'))
    expect((screen.getByPlaceholderText('密码') as HTMLInputElement).value).toBe('op-secret')
    fireEvent.click(screen.getByText('审核人员 reviewer'))
    await waitFor(() => expect((screen.getByPlaceholderText('用户名') as HTMLInputElement).value).toBe('trial-rv'))
    expect((screen.getByPlaceholderText('密码') as HTMLInputElement).value).toBe('rv-secret')
  })
})
