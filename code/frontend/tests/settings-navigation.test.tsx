import { transferableAbortController } from 'node:util'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RouterProvider, type RouteObject } from 'react-router-dom'
import { useAuthStore } from '@/stores/auth'

// Keep the production route tree and ProtectedRoute; isolate page internals and I/O.
const entry = vi.hoisted(() => ({ path: '/settings' }))
vi.mock('react-router-dom', async importOriginal => {
  const actual = await importOriginal<typeof import('react-router-dom')>()
  return { ...actual, createBrowserRouter: (routes: RouteObject[]) =>
    actual.createMemoryRouter(routes, { initialEntries: [entry.path] }) }
})
vi.mock('@/layouts/MainLayout', async () => {
  const { Outlet } = await import('react-router-dom')
  return { default: () => <main data-testid="authenticated-shell"><Outlet /></main> }
})
vi.mock('@/views/LoginView', () => ({ default: () => <h1>Login boundary</h1> }))
vi.mock('@/views/DashboardView', () => ({ default: () => <h1>Dashboard boundary</h1> }))
vi.mock('@/views/CreateTaskView', () => ({ default: () => null }))
vi.mock('@/views/TaskObjectView', () => ({ default: () => null }))
vi.mock('@/views/AssistantView', () => ({ default: () => null }))
vi.mock('@/views/settings/RuleSettings', () => ({ default: () => <h1>Rule module boundary</h1> }))
vi.mock('@/views/settings/GlossarySettings', () => ({ default: () => <h1>Glossary module boundary</h1> }))

type TestRouter = Awaited<typeof import('@/router')>['router']
let router: TestRouter | undefined
async function open(path: string) {
  entry.path = path
  // Re-evaluate only the exported router so each case starts at its own URL.
  vi.resetModules()
  vi.doMock('@/stores/auth', () => ({ useAuthStore }))
  router = (await import('@/router')).router
  render(<RouterProvider router={router} />)
  return router
}

beforeEach(() => {
  // React Router uses Node Request in jsdom; its signal must come from Node too.
  vi.stubGlobal('AbortController', transferableAbortController().constructor)
  useAuthStore.getState().logout()
})
afterEach(() => {
  cleanup()
  router?.dispose()
  router = undefined
  vi.unstubAllGlobals()
  useAuthStore.getState().logout()
})

describe('settings navigation uses the production authentication and route tree', () => {
  it.each(['/settings', '/settings/rules', '/settings/glossary'])('protects signed-out direct access to %s', async path => {
    const current = await open(path)
    await screen.findByRole('heading', { name: 'Login boundary' })
    expect(current.state.location.pathname).toBe('/login')
    expect(current.state.location.state).toEqual({ redirect: path })
    expect(screen.queryByTestId('authenticated-shell')).toBeNull()
    expect(screen.queryByRole('heading', { name: /module boundary/ })).toBeNull()
  })

  it.each(['operator', 'reviewer'] as const)('defaults authenticated %s settings access to rules', async role => {
    useAuthStore.getState().setAuth('offline-navigation-token', role, 'Offline navigation')
    const current = await open('/settings')
    await screen.findByRole('heading', { name: 'Rule module boundary' })
    expect(current.state.location.pathname).toBe('/settings/rules')
    expect(screen.getByTestId('authenticated-shell')).toBeTruthy()
    expect(screen.queryByRole('heading', { name: 'Glossary module boundary' })).toBeNull()
  })

  it('mounts each child in the settings layout while navigating between modules', async () => {
    useAuthStore.getState().setAuth('offline-navigation-token', 'reviewer', 'Offline navigation')
    const current = await open('/settings/rules')
    await screen.findByRole('heading', { name: 'Rule module boundary' })
    expect(screen.getByRole('heading', { name: '设置', exact: true })).toBeTruthy()
    fireEvent.click(screen.getByRole('link', { name: '术语管理' }))
    await screen.findByRole('heading', { name: 'Glossary module boundary' })
    expect(screen.queryByRole('heading', { name: 'Rule module boundary' })).toBeNull()
    expect(current.state.location.pathname).toBe('/settings/glossary')
    fireEvent.click(screen.getByRole('link', { name: '规则维护' }))
    await screen.findByRole('heading', { name: 'Rule module boundary' })
    expect(screen.queryByRole('heading', { name: 'Glossary module boundary' })).toBeNull()
  })

  it('blocks the next settings navigation after logout', async () => {
    useAuthStore.getState().setAuth('offline-navigation-token', 'reviewer', 'Offline navigation')
    const current = await open('/settings/rules')
    await screen.findByRole('heading', { name: 'Rule module boundary' })
    act(() => useAuthStore.getState().logout())
    await waitFor(() => expect(current.state.location.pathname).toBe('/login'))
    expect(current.state.location.state).toEqual({ redirect: '/settings/rules' })
  })
})
