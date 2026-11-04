import { render, screen, fireEvent, cleanup } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import MainLayout from '@/layouts/MainLayout'

vi.mock('@/views/AssistantView', () => ({ default: () => null }))
vi.mock('@/api', () => ({ http: { get: () => Promise.resolve({ data: {} }) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (value: unknown) => unknown) => selector({ role: 'operator', displayName: 'Offline', logout: vi.fn() }) }))
afterEach(cleanup)
function Location() { return <div data-testid="location">{useLocation().pathname}</div> }
function setup(path: string) {
  render(<MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><Routes><Route element={<MainLayout />}><Route path="*" element={<Location />} /></Route></Routes></MemoryRouter>)
}
it('offers settings to a logged-in operator and navigates to rules', () => {
  setup('/dashboard')
  const button = screen.getByRole('button', { name: '设置' })
  expect(button.getAttribute('aria-current')).toBeNull()
  fireEvent.click(button)
  expect(screen.getByTestId('location').textContent).toBe('/settings/rules')
  expect(screen.getByRole('button', { name: '设置' }).getAttribute('aria-current')).toBe('page')
})
it('keeps settings selected on the glossary route', () => {
  setup('/settings/glossary')
  expect(screen.getByRole('button', { name: '设置' }).getAttribute('aria-current')).toBe('page')
})
