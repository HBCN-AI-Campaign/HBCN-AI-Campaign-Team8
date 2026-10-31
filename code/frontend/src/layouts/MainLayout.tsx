import { useEffect, useState } from 'react'
import { Layout, Tag, Avatar, Button, Dropdown, Tooltip, type MenuProps } from 'antd'
import { RobotOutlined } from '@ant-design/icons'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAuthStore } from '@/stores/auth'
import './MainLayout.css'
import { http } from '@/api'
import AssistantDock from '@/components/AssistantDock'

const { Header, Content } = Layout

/** 顶栏版本标签：显示当前解析引擎版本，便于测试时回追是哪个版本。 */
function VersionTag() {
  const [meta, setMeta] = useState<{ app_version?: string; parse_engine_version?: string; parse_engine_changelog?: Record<string, string> } | null>(null)
  useEffect(() => {
    let alive = true
    http.get('/api/meta')
      .then((res) => { if (alive) setMeta(res.data) })
      .catch(() => { /* 版本信息缺失不影响业务页面 */ })
    return () => { alive = false }
  }, [])
  if (!meta?.parse_engine_version) return null
  const version = meta.parse_engine_version
  const note = meta.parse_engine_changelog?.[version] || ''
  return (
    <Tooltip title={note ? `解析引擎 v${version}：${note}` : `解析引擎 v${version}`}>
      <Tag color="blue" style={{ marginInlineEnd: 0, fontVariantNumeric: 'tabular-nums' }}>
        解析 v{version}
      </Tag>
    </Tooltip>
  )
}

function roleTag(role: string): { label: string; color: string } {
  const map: Record<string, { label: string; color: string }> = {
    reviewer: { label: '审核人员', color: 'success' },
    operator: { label: '业务经办人', color: 'warning' },
  }
  return map[role] || { label: '未知', color: 'default' }
}

export default function MainLayout() {
  const navigate = useNavigate()
  const isAssistant = useLocation().pathname === '/assistant'
  const displayName = useAuthStore((s) => s.displayName)
  const role = useAuthStore((s) => s.role)
  const logout = useAuthStore((s) => s.logout)

  const tag = roleTag(role)

  const menuItems: MenuProps['items'] = [{ key: 'logout', label: '退出登录' }]
  const onMenuClick: MenuProps['onClick'] = ({ key }) => {
    if (key === 'logout') {
      logout()
      navigate('/login')
    }
  }

  return (
    <Layout style={{ height: '100%' }}>
      <Header
        className="main-header"
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          background: '#fff',
          borderBottom: '1px solid #e2e8f0',
        }}
      >
        {/* 无侧边栏：顶栏左侧显示品牌，点击回工作台 */}
        <div
          className="main-header-brand"
          style={{ fontWeight: 600, display: 'flex', alignItems: 'center', gap: 8, cursor: 'pointer' }}
          onClick={() => navigate('/dashboard')}
        >
          <span
            className="main-header-logo"
            style={{
              width: 26,
              height: 26,
              borderRadius: 7,
              background: 'var(--blue)',
              color: '#fff',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontWeight: 700,
              fontSize: 14,
            }}
          >
            贷
          </span>
          <span className="platform-name">境外贷款单据审核平台</span>
        </div>

        <div className="main-header-user" style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <VersionTag />
          {role === 'reviewer' && <Button type={isAssistant ? 'primary' : 'text'} icon={<RobotOutlined />} onClick={() => navigate('/assistant')}>慧眼助手</Button>}
          <Tag color={tag.color}>{tag.label}</Tag>
          <span className="main-header-display-name" style={{ fontSize: 13, color: 'var(--muted)' }}>{displayName}</span>
          <Dropdown menu={{ items: menuItems, onClick: onMenuClick }} placement="bottomRight">
            <Avatar size={32} style={{ cursor: 'pointer', background: 'var(--blue)' }}>
              {displayName?.slice(0, 1)}
            </Avatar>
          </Dropdown>
        </div>
      </Header>

      <Content style={{ background: 'var(--bg)', padding: isAssistant ? 0 : 20, overflow: isAssistant ? 'hidden' : 'auto', minHeight: 0 }}>
        <Outlet />
      </Content>

      {/* 悬浮式「慧眼助手」：右下角触发按钮 + 右侧抽屉；组件内部判断仅 reviewer 且非全屏助手页时显示 */}
      <AssistantDock />
    </Layout>
  )
}
