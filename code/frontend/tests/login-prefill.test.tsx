import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { App } from 'antd'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LoginView from '@/views/LoginView'

const { login, setAuth, deployment } = vi.hoisted(() => ({ login: vi.fn(), setAuth: vi.fn(), deployment: { base: '/trial/' } }))
vi.mock('@/deployment', () => ({ get appBase() { return deployment.base }, appPath: (path: string) => deployment.base === '/' ? path : `/trial${path}` }))
vi.mock('@/api', () => ({ api: { login } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (select: (state: unknown) => unknown) => select({ setAuth }) }))
beforeEach(() => { deployment.base = '/trial/'; vi.stubEnv('VITE_PUBLIC_TRIAL_LOGIN', '') })
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.clearAllMocks() })

describe('explicitly shared trial login preset', () => {
  it.each([
    ['maker', '经办人 Maker', 'VITE_DEV_MAKER_PASSWORD', 'configured-maker-only'],
    ['checker', '复核人 Checker', 'VITE_DEV_CHECKER_PASSWORD', 'configured-checker-only'],
  ])('uses the local development password for the %s shortcut', async (username, label, setting, password) => {
    deployment.base = '/'
    vi.stubEnv(setting, password)
    login.mockResolvedValue({ access_token: 'fixture-token', role: username === 'maker' ? 'operator' : 'reviewer', display_name: '本机测试', user_id: 1 })
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: label }))
    await waitFor(() => expect(login).toHaveBeenCalledExactlyOnceWith(username, password, expect.any(AbortSignal)))
  })

  it.each([
    ['maker', '经办人 Maker', 'maker123'],
    ['checker', '复核人 Checker', 'checker123'],
  ])('keeps the new-database default for an unconfigured %s shortcut', async (username, label, password) => {
    deployment.base = '/'
    vi.stubEnv('VITE_DEV_MAKER_PASSWORD', '')
    vi.stubEnv('VITE_DEV_CHECKER_PASSWORD', '')
    login.mockResolvedValue({ access_token: 'fixture-token', role: username === 'maker' ? 'operator' : 'reviewer', display_name: '本机测试', user_id: 1 })
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    fireEvent.click(screen.getByRole('button', { name: label }))
    await waitFor(() => expect(login).toHaveBeenCalledExactlyOnceWith(username, password, expect.any(AbortSignal)))
  })

  it.each([
    ['maker', '经办人 Maker', 'operator', '经办人'],
    ['checker', '复核人 Checker', 'reviewer', '复核人'],
  ])('keeps configured %s credentials behind business role labels', async (kind, label, role, alias) => {
    deployment.base = '/'
    const username = `team9-${kind}`
    vi.stubEnv(`VITE_DEV_${kind.toUpperCase()}_USERNAME`, username)
    vi.stubEnv(`VITE_DEV_${kind.toUpperCase()}_PASSWORD`, 'configured-only')
    login.mockResolvedValue({ access_token: 'fixture-token', role, display_name: username, user_id: 1 })
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    expect(screen.queryByText(/team9/i)).toBeNull()
    expect(screen.getByAltText('HSBC').getAttribute('src')).toBe('/brand/hsbc-masterbrand.svg')
    fireEvent.click(screen.getByRole('button', { name: label }))
    await waitFor(() => expect(login).toHaveBeenCalledExactlyOnceWith(username, 'configured-only', expect.any(AbortSignal)))
    expect((screen.getByPlaceholderText(/^用户名/) as HTMLInputElement).value).toBe(alias)
    expect(await screen.findByText(`欢迎，${alias}`)).toBeTruthy()
  })

  it.each(['maker', 'Maker', '经办人', '初审人', 'checker', 'Checker', '复核人', '审核人'])(
    'resolves typed role %s to the configured station account', async alias => {
      deployment.base = '/'
      vi.stubEnv('VITE_DEV_MAKER_USERNAME', 'team9-maker')
      vi.stubEnv('VITE_DEV_CHECKER_USERNAME', 'team9-checker')
      const maker = ['maker', 'Maker', '经办人', '初审人'].includes(alias)
      login.mockResolvedValue({ access_token: 'fixture-token', role: maker ? 'operator' : 'reviewer', display_name: '已分配人员', user_id: 1 })
      render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
      fireEvent.change(screen.getByPlaceholderText(/^用户名/), { target: { value: alias } })
      fireEvent.change(screen.getByPlaceholderText('密码'), { target: { value: 'typed-password' } })
      fireEvent.click(screen.getByRole('button', { name: /登\s*录/ }))
      await waitFor(() => expect(login).toHaveBeenCalledExactlyOnceWith(maker ? 'team9-maker' : 'team9-checker', 'typed-password', expect.any(AbortSignal)))
    })

  it('loads configured role shortcuts at a root deployment when explicitly enabled', async () => {
    deployment.base = '/'
    vi.stubEnv('VITE_PUBLIC_TRIAL_LOGIN', 'true')
    const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({
      accounts: [{ label: '业务经办人', username: 'synthetic-op', password: 'synthetic-password' }],
    }) })
    vi.stubGlobal('fetch', fetcher)
    login.mockResolvedValue({ access_token: 'fixture-token', role: 'operator', display_name: '测试经办人', user_id: 1 })
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    fireEvent.click(await screen.findByRole('button', { name: '业务经办人' }))
    await waitFor(() => expect(login).toHaveBeenCalledExactlyOnceWith('synthetic-op', 'synthetic-password', expect.any(AbortSignal)))
    expect(fetcher.mock.calls[0][0]).toBe('/login-prefill.json')
    expect(setAuth).toHaveBeenCalledWith('fixture-token', 'operator', '测试经办人', 1)
  })

  it('does not fetch shared credentials at the root when the option is off', () => {
    deployment.base = '/'
    const fetcher = vi.fn()
    vi.stubGlobal('fetch', fetcher)
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    expect(fetcher).not.toHaveBeenCalled()
  })

  it('fills only the public preset and still authenticates through the real login API', async () => {
    const fetcher = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ username: 'trial-fixture', password: 'synthetic-fixture-only' }) })
    vi.stubGlobal('fetch', fetcher)
    login.mockResolvedValue({ access_token: 'fixture-token', role: 'reviewer', display_name: '试用审核', user_id: 2 })
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    await waitFor(() => expect((screen.getByPlaceholderText(/^用户名/) as HTMLInputElement).value).toBe('trial-fixture'))
    expect((screen.getByPlaceholderText('密码') as HTMLInputElement).value).toBe('synthetic-fixture-only')
    expect(fetcher.mock.calls[0][0]).toBe('/trial/login-prefill.json')
    expect(screen.getByText(/该账号由所有访问者共用/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /登\s*录/ }))
    await waitFor(() => expect(login).toHaveBeenCalledWith('trial-fixture', 'synthetic-fixture-only', expect.any(AbortSignal)))
    expect(setAuth).toHaveBeenCalledWith('fixture-token', 'reviewer', '试用审核', 2)
  })

  it('keeps manual login usable when no public preset is configured', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false }))
    render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
    fireEvent.change(screen.getByPlaceholderText(/^用户名/), { target: { value: 'own-account' } })
    expect((screen.getByPlaceholderText(/^用户名/) as HTMLInputElement).value).toBe('own-account')
    expect((screen.getByPlaceholderText('密码') as HTMLInputElement).value).toBe('')
  })

  it('authenticates the selected role with one click using the configured account', async () => {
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
    await waitFor(() => expect((screen.getByPlaceholderText(/^用户名/) as HTMLInputElement).value).toBe('trial-op'))
    expect((screen.getByPlaceholderText('密码') as HTMLInputElement).value).toBe('op-secret')
    fireEvent.click(screen.getByText('审核人员 reviewer'))
    await waitFor(() => expect((screen.getByPlaceholderText(/^用户名/) as HTMLInputElement).value).toBe('trial-rv'))
    expect((screen.getByPlaceholderText('密码') as HTMLInputElement).value).toBe('rv-secret')
    await waitFor(() => expect(login).toHaveBeenCalledExactlyOnceWith('trial-rv', 'rv-secret', expect.any(AbortSignal)))
  })
})
