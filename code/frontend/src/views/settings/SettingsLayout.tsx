import { NavLink, Outlet } from 'react-router-dom'
import { lazy, Suspense, useState } from 'react'
import { Spin } from 'antd'
import './SettingsLayout.css'

const RuleSettings = lazy(() => import('./RuleSettings'))
const GlossarySettings = lazy(() => import('./GlossarySettings'))
const ReviewModelSettings = lazy(() => import('./ReviewModelSettings'))
const tabs = [
  { key: 'rules', label: '规则维护' },
  { key: 'glossary', label: '术语管理' },
  { key: 'review-model', label: '审核模型' },
] as const

export default function SettingsLayout({ floating = false }: { floating?: boolean } = {}) {
  const [activeTab, setActiveTab] = useState<string>('rules')
  return <section className="settings-layout" aria-labelledby="settings-heading">
    <h1 id="settings-heading">{floating ? '审核设置' : '设置'}</h1>
    <nav className="settings-layout-tabs" aria-label="设置页面">
      {tabs.map(tab => floating
        ? <button key={tab.key} type="button" aria-current={activeTab === tab.key ? 'page' : undefined}
          onClick={() => setActiveTab(tab.key)}>{tab.label}</button>
        : <NavLink key={tab.key} to={`/settings/${tab.key}`}>{tab.label}</NavLink>)}
    </nav>
    <div className="settings-layout-content">{floating
      ? <Suspense fallback={<Spin tip="加载设置"><div style={{ minHeight: 200 }} /></Spin>}>
        {activeTab === 'rules' ? <RuleSettings reviewBindingConnected />
          : activeTab === 'glossary' ? <GlossarySettings /> : <ReviewModelSettings />}
      </Suspense>
      : <Outlet />}</div>
  </section>
}
