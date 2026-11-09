import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { App } from 'antd'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LoginView from '@/views/LoginView'
import type { LoginResp } from '@/types'

const { login, setAuth } = vi.hoisted(() => ({ login: vi.fn(), setAuth: vi.fn() }))
vi.mock('@/api', () => ({ api: { login } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (value: unknown) => unknown) => selector({ setAuth }) }))
vi.mock('@/deployment', () => ({ appBase: '/', appPath: (value: string) => value }))

const response = { access_token: 'isolated-token', role: 'operator', display_name: '隔离账号', user_id: 1 } as LoginResp
function mount() {
  const view = render(<MemoryRouter><App><LoginView /></App></MemoryRouter>)
  const username = screen.getByPlaceholderText(/用户名/) as HTMLInputElement
  const password = screen.getByPlaceholderText('密码') as HTMLInputElement
  fireEvent.change(username, { target: { value: 'isolated-user' } })
  fireEvent.change(password, { target: { value: 'isolated-password' } })
  return { ...view, username, password, form: username.closest('form')! }
}
beforeEach(() => { vi.resetAllMocks(); vi.stubEnv('VITE_PUBLIC_TRIAL_LOGIN', '') })
afterEach(() => { cleanup(); vi.unstubAllEnvs() })

describe('login in-flight interaction (isolated)', () => {
  it('a second form submission cannot start a second login or edit the pending credentials', async () => {
    let finish!: (value: LoginResp) => void
    login.mockReturnValue(new Promise(resolve => { finish = resolve }))
    const view = mount()
    await act(async () => fireEvent.submit(view.form))
    expect(login).toHaveBeenCalledTimes(1)
    expect(view.username.disabled).toBe(true)
    expect(view.password.disabled).toBe(true)
    await act(async () => fireEvent.submit(view.form))
    expect(login).toHaveBeenCalledTimes(1)
    await act(async () => finish(response))
    expect(setAuth).toHaveBeenCalledExactlyOnceWith(response.access_token, response.role, response.display_name, response.user_id)
  })

  it('unmount aborts login and a late success cannot replace the current identity', async () => {
    let finish!: (value: LoginResp) => void
    login.mockReturnValue(new Promise(resolve => { finish = resolve }))
    const view = mount()
    await act(async () => fireEvent.submit(view.form))
    const signal = login.mock.calls[0][2] as AbortSignal
    expect(signal.aborted).toBe(false)
    view.unmount()
    expect(signal.aborted).toBe(true)
    await act(async () => finish(response))
    expect(setAuth).not.toHaveBeenCalled()
  })

  it('a rejected login releases the form for an intentional retry', async () => {
    login.mockRejectedValueOnce(new Error('isolated authentication failure')).mockResolvedValue(response)
    const view = mount()
    await act(async () => fireEvent.submit(view.form))
    expect(view.username.disabled).toBe(false)
    expect(setAuth).not.toHaveBeenCalled()
    await act(async () => fireEvent.submit(view.form))
    expect(login).toHaveBeenCalledTimes(2)
    expect(setAuth).toHaveBeenCalledTimes(1)
  })
})
