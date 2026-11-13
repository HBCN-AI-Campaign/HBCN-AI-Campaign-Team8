import { NavLink, Outlet } from 'react-router-dom'
import './SettingsLayout.css'

export default function SettingsLayout() {
  return <section className="settings-layout" aria-labelledby="settings-heading">
    <h1 id="settings-heading">设置</h1>
    <nav className="settings-layout-tabs" aria-label="设置页面">
      <NavLink to="/settings/rules">规则维护</NavLink>
      <NavLink to="/settings/glossary">术语管理</NavLink>
      <NavLink to="/settings/review-model">审核模型</NavLink>
    </nav>
    <div className="settings-layout-content"><Outlet /></div>
  </section>
}
