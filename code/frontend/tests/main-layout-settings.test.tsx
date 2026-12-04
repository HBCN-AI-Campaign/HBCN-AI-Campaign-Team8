import { render, screen, fireEvent, cleanup } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import MainLayout from '@/layouts/MainLayout'
import { useEffect, useState } from 'react'

vi.mock('@/views/AssistantView', () => ({ default: () => null }))
vi.mock('@/views/settings/RuleSettings', () => ({ default: ({ reviewBindingConnected }: { reviewBindingConnected: boolean }) =>
  <div>原规则组件{reviewBindingConnected ? '已接线' : ''}</div> }))
vi.mock('@/views/settings/GlossarySettings', () => ({ default: () => <div>原术语组件</div> }))
vi.mock('@/views/settings/ReviewModelSettings', () => ({ default: () => <div>原模型组件</div> }))
vi.mock('@/api', () => ({ http: { get: () => Promise.resolve({ data: {} }) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: (selector: (value: unknown) => unknown) => selector({ role: 'operator', displayName: 'Offline', logout: vi.fn() }) }))
afterEach(()=>{cleanup();vi.unstubAllEnvs()})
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

it('keeps the same review instance, reading state and URL through settings tabs and both close controls', async () => {
  const loadCase = vi.fn()
  const unloadCase = vi.fn()
  function Review() {
    const [material, selectMaterial] = useState('合同')
    const [tab, selectTab] = useState('审核')
    useEffect(() => { loadCase(); return unloadCase }, [])
    return <><Location /><button onClick={() => selectMaterial('发票')}>选择发票</button>
      <button onClick={() => selectTab('原文')}>切原文</button>
      <div data-testid="reading" style={{ height: 100, overflow: 'auto' }}>
        <div style={{ height: 2000 }}>{material} / {tab}<details><summary>风险明细</summary>已存审核内容</details></div>
      </div></>
  }
  render(<MemoryRouter initialEntries={['/tasks/2026-0006?run=27']} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <Routes><Route element={<MainLayout />}><Route path="tasks/:code" element={<Review />} /></Route></Routes>
  </MemoryRouter>)
  fireEvent.click(screen.getByText('选择发票'))
  fireEvent.click(screen.getByText('切原文'))
  const reading = screen.getByTestId('reading')
  const details = reading.querySelector('details')!
  details.open = true
  reading.scrollTop = 430
  const settings = () => screen.getByRole('button', { name: '设置', exact: true })
  fireEvent.click(settings())
  expect(await screen.findByText('原规则组件已接线')).toBeTruthy()
  const drawer = screen.getByRole('dialog').closest('.ant-drawer')!
  expect((drawer as HTMLElement).style.top).toBe('var(--loan-header-bottom, 48px)')
  expect((drawer as HTMLElement).style.getPropertyValue('--loan-header-bottom')).toBe('48px')
  expect((drawer.querySelector('.ant-drawer-content-wrapper') as HTMLElement).style.width).toBe('100%')
  expect(settings().getAttribute('aria-expanded')).toBe('true')
  fireEvent.click(screen.getByRole('button', { name: '术语管理' }))
  expect(await screen.findByText('原术语组件')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '审核模型' }))
  expect(await screen.findByText('原模型组件')).toBeTruthy()
  fireEvent.click(settings())
  expect(settings().getAttribute('aria-expanded')).toBe('false')
  fireEvent.click(settings())
  fireEvent.click(screen.getByRole('button', { name: 'Close' }))
  expect(settings().getAttribute('aria-expanded')).toBe('false')
  expect(screen.getByTestId('location').textContent).toBe('/tasks/2026-0006')
  expect(screen.getByTestId('reading')).toBe(reading)
  expect(reading.textContent).toContain('发票 / 原文')
  expect(details.open).toBe(true)
  expect(reading.scrollTop).toBe(430)
  expect(loadCase).toHaveBeenCalledTimes(1)
  expect(unloadCase).not.toHaveBeenCalled()
})

it.each([
  ['/dashboard', '慧眼助手', '100px', 'var(--loan-header-bottom, 64px)'],
  ['/tasks/LOCAL', '设置', '84px', 'var(--loan-header-bottom, 48px)'],
])('shares the mounted header boundary with the detached overlay at %s', async(path,button,bottom,top)=>{
  vi.stubEnv('BASE_URL','/loan/')
  setup(path)
  const layout=screen.getByRole('navigation',{name:'平台导航'}).parentElement!
  expect(layout.style.getPropertyValue('--loan-header-bottom')).toBe(bottom)
  expect(layout.style.getPropertyValue('--loan-workspace-height')).toBe('100%')
  expect((layout.querySelector('.ant-layout-content') as HTMLElement).style.flex).toBe('1 1 0px')
  fireEvent.click(screen.getByRole('button',{name:button,exact:true}))
  const dialog=await screen.findByRole('dialog')
  const drawer=dialog.closest('.ant-drawer') as HTMLElement
  expect(drawer.style.getPropertyValue('--loan-header-bottom')).toBe(bottom)
  expect(drawer.style.top).toBe(top)
})

it('uses shared home and tools in mounted navigation while standalone brand remains native',()=>{
  setup('/dashboard')
  expect(screen.getByRole('link',{name:'返回我的待办'}).getAttribute('href')).toBe('/dashboard')
  cleanup();vi.stubEnv('BASE_URL','/loan/');setup('/dashboard')
  expect(screen.getByRole('link',{name:'返回工作台'}).getAttribute('href')).toBe('/')
  expect(screen.getByRole('link',{name:'知识库'}).getAttribute('href')).toBe('/loan/assistant?panel=knowledge')
  expect(screen.getByRole('link',{name:'慧眼助手'}).getAttribute('href')).toBe('/loan/assistant')
})
