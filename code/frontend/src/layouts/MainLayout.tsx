import { useState, type CSSProperties } from 'react'
import { Layout, Tag, Avatar, Button, Dropdown, Drawer, type MenuProps } from 'antd'
import AssistantView from '@/views/AssistantView'
import SettingsLayout from '@/views/settings/SettingsLayout'
import '@/assistant/assistant-panels.css'
import { RobotOutlined } from '@ant-design/icons'
import { Link, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAuthStore } from '@/stores/auth'
import { appPath } from '@/deployment'
import './MainLayout.css'

const { Header, Content } = Layout

function roleTag(role: string): { label: string; color: string } {
  const map: Record<string, { label: string; color: string }> = {
    reviewer: { label: 'Checker（复核人）', color: 'success' },
    operator: { label: 'Maker（经办人）', color: 'warning' },
  }
  return map[role] || { label: '未知', color: 'default' }
}

export default function MainLayout() {
  const navigate = useNavigate()
  const location = useLocation()
  const isAssistant = location.pathname === '/assistant'
  const isSettings = location.pathname === '/settings' || location.pathname.startsWith('/settings/')
  const taskMatch = location.pathname.match(/^\/tasks\/([^/]+)$/)
  const taskCode = taskMatch ? decodeURIComponent(taskMatch[1]) : ''
  const shellVariables = {
    '--loan-header-bottom': `${(import.meta.env.BASE_URL === '/loan/' ? 36 : 0) + (taskCode ? 48 : 64)}px`,
    '--loan-workspace-height': '100%',
  } as CSSProperties
  const [assistantOpen,setAssistantOpen]=useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const displayName = useAuthStore((s) => s.displayName)
  const role = useAuthStore((s) => s.role)
  const logout = useAuthStore((s) => s.logout)

  const tag = roleTag(role)

  const menuItems: MenuProps['items'] = [{ key: 'logout', label: '退出登录' }]
  const onMenuClick: MenuProps['onClick'] = ({ key }) => {
    if (key === 'logout') {
      if(import.meta.env.BASE_URL==='/loan/'){void fetch('/api/logout',{method:'POST'}).finally(()=>{logout();window.location.replace('/')});return}
      logout()
      navigate('/login')
    }
  }

  return (
    <Layout style={{ height: '100%', ...shellVariables }}>
      {import.meta.env.BASE_URL==='/loan/'&&<nav className="platform-navigation" aria-label="平台导航"><a href="/">工作台</a><a href="/loan/dashboard" aria-current={!isAssistant ? "page" : undefined}>贷款审核</a><a href="/guarantee/workbench">担保审核</a><a href="/loan/assistant" aria-current={isAssistant && !location.search.includes("panel=knowledge") ? "page" : undefined}>慧眼助手</a><a href="/loan/assistant?panel=knowledge" aria-current={isAssistant && location.search.includes("panel=knowledge") ? "page" : undefined}>知识库</a></nav>}
      <Header
        className={`main-header${taskCode ? ' main-header-task' : ''}`}
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          background: '#fff',
          borderBottom: '1px solid #d7d8d6',
        }}
      >
        {/* 无侧边栏：顶栏左侧显示品牌，点击回工作台 */}
        {import.meta.env.BASE_URL === '/loan/' ? <a href="/" aria-label="返回工作台" className="main-header-brand" style={{ fontWeight: 500, display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
          <img src={appPath('/brand/hsbc-masterbrand.svg')} alt="HSBC" style={{ width: 90, height: 26, objectFit: 'contain' }} />
          <span className="platform-name">跨境汇通——信贷服务智审平台</span>
        </a> : <Link to="/dashboard" aria-label="返回我的待办" className="main-header-brand" style={{ fontWeight: 500, display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}>
          <img src={appPath('/brand/hsbc-masterbrand.svg')} alt="HSBC" style={{ width: 90, height: 26, objectFit: 'contain' }} />
          <span className="platform-name">跨境汇通——信贷服务智审平台</span>
        </Link>}

        <div className="main-header-user" style={{ display: 'flex', alignItems: 'center' }}>
          <Button className="main-header-settings" aria-label="设置" type={isSettings || (taskCode && settingsOpen) ? 'primary' : 'text'}
            aria-current={isSettings ? 'page' : undefined} aria-expanded={taskCode ? settingsOpen : undefined}
            onClick={() => taskCode ? setSettingsOpen(value => !value) : navigate('/settings/rules')}>设置</Button>
          {!taskCode && (role === 'reviewer' || role === 'operator') && <Button type={isAssistant || assistantOpen ? 'primary' : 'text'} icon={<RobotOutlined />} aria-label="慧眼助手" aria-expanded={assistantOpen} onClick={() => { if (!isAssistant) setAssistantOpen(value=>!value) }}>慧眼助手</Button>}
          <Tag color={tag.color}>{tag.label}</Tag>
          <span className="main-header-display-name" style={{ fontSize: 13, color: 'var(--muted)' }}>{/^team9[-_](maker|checker)$/i.test(displayName || '') ? tag.label : displayName}</span>
          <Dropdown menu={{ items: menuItems, onClick: onMenuClick }} placement="bottomRight">
            <Avatar size={32} style={{ cursor: 'pointer', background: 'var(--blue)' }}>
              {displayName?.slice(0, 1)}
            </Avatar>
          </Dropdown>
        </div>
      </Header>

      <Content style={{ background: 'var(--bg)', padding: isAssistant ? 0 : taskCode ? 8 : 20, overflow: isAssistant || taskCode ? 'hidden' : 'auto', flex: '1 1 0', minHeight: 0 }}>
        <Outlet />
      </Content>
      {taskCode && <Drawer title="设置" placement="right" open={settingsOpen}
        onClose={() => setSettingsOpen(false)} mask={false} push={false}
        destroyOnHidden autoFocus={false} width="100%"
        rootClassName="settings-float-drawer" rootStyle={{ ...shellVariables, top: 'var(--loan-header-bottom, 48px)' }}
        styles={{ body: { padding: 20, overflow: 'auto' } }}>
        <SettingsLayout floating />
      </Drawer>}
      {!isAssistant && !taskCode && (role === 'reviewer' || role === 'operator') && <Drawer rootClassName="assistant-float-drawer" className="assistant-float-shell"
        placement="right" open={assistantOpen} onClose={()=>setAssistantOpen(false)} mask={false} push={false}
        closable={false} destroyOnHidden={false} autoFocus={false} width="min(66.6667vw, 980px)" zIndex={900}
        rootStyle={{...shellVariables,top:'var(--loan-header-bottom, 64px)'}} styles={{body:{padding:0,overflow:'hidden'}}}>
        <AssistantView floating taskCode={taskCode} onCollapse={()=>setAssistantOpen(false)}/>
      </Drawer>}
    </Layout>
  )
}
