import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { expect, it } from 'vitest'
import SettingsLayout from '@/views/settings/SettingsLayout'

function HistoryControls() {
  const navigate = useNavigate()
  return <><button onClick={() => navigate(-1)}>后退</button><button onClick={() => navigate(1)}>前进</button></>
}
function setup(path: string) {
  render(<MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <HistoryControls />
    <Routes><Route path="/settings" element={<SettingsLayout />}>
      <Route path="rules" element={<div>规则页面内容</div>} />
      <Route path="glossary" element={<div>术语页面内容</div>} />
    </Route></Routes>
  </MemoryRouter>)
}
it('renders the directly addressed child with its active navigation link', () => {
  setup('/settings/glossary')
  expect(screen.getByRole('heading', { name: '设置' })).toBeTruthy()
  expect(screen.getByText('术语页面内容')).toBeTruthy()
  expect(screen.getByRole('link', { name: '术语管理' }).getAttribute('aria-current')).toBe('page')
  expect(screen.getByRole('link', { name: '规则维护' }).getAttribute('aria-current')).toBeNull()
})
it('keeps the outlet and active navigation synchronized across clicks, back and forward', async () => {
  setup('/settings/rules')
  expect(screen.getByRole('link', { name: '术语管理' }).getAttribute('href')).toBe('/settings/glossary')
  expect(screen.getByRole('link', { name: '规则维护' }).getAttribute('href')).toBe('/settings/rules')
  fireEvent.click(screen.getByRole('link', { name: '术语管理' }))
  expect(await screen.findByText('术语页面内容')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '后退' }))
  expect(await screen.findByText('规则页面内容')).toBeTruthy()
  expect(screen.getByRole('link', { name: '规则维护' }).getAttribute('aria-current')).toBe('page')
  fireEvent.click(screen.getByRole('button', { name: '前进' }))
  expect(await screen.findByText('术语页面内容')).toBeTruthy()
  expect(screen.getByRole('link', { name: '术语管理' }).getAttribute('aria-current')).toBe('page')
})
