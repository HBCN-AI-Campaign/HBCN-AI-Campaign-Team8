import { useEffect, useRef, useState } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import { Card, Form, Input, Button, Space, App } from 'antd'
import { UserOutlined, LockOutlined } from '@ant-design/icons'
import { api } from '@/api'
import { useAuthStore } from '@/stores/auth'
import { appBase, appPath } from '@/deployment'
import { accountDisplayName, expertAccounts, expertAccountForLogin, loginUsername } from '@/accountLabels'

interface LocationState {
  redirect?: string
}

interface PresetAccount {
  u: string
  p: string
  label: string
}

/** 接受单账号 {username,password} 或多账号 {accounts:[{label,username,password}]}。 */
function readPresets(data: unknown): PresetAccount[] {
  if (!data || typeof data !== 'object') return []
  const pick = (raw: unknown, label: string): PresetAccount | null => {
    if (!raw || typeof raw !== 'object') return null
    const { username, password } = raw as Record<string, unknown>
    if (typeof username !== 'string' || typeof password !== 'string' || !username || !password) return null
    return { u: username, p: password, label: expertAccountForLogin(username)?.name || (typeof (raw as Record<string, unknown>).label === 'string' ? accountDisplayName((raw as Record<string, string>).label) : label) }
  }
  const { accounts } = data as { accounts?: unknown }
  if (Array.isArray(accounts)) {
    return accounts.map((a) => pick(a, '')).filter((a): a is PresetAccount => a !== null)
  }
  const single = pick(data, '共享试用账号')
  return single ? [single] : []
}

export default function LoginView() {
  const navigate = useNavigate()
  const location = useLocation()
  const setAuth = useAuthStore((s) => s.setAuth)
  const { message } = App.useApp()

  const [form] = Form.useForm<{ username: string; password: string }>()
  const [loading, setLoading] = useState(false)
  const [publicTrialLogin, setPublicTrialLogin] = useState(false)
  const [publicPresets, setPublicPresets] = useState<PresetAccount[]>([])
  const lifecycle = useRef<AbortController | null>(null)
  const submitting = useRef<AbortSignal | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    lifecycle.current = controller
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (appBase !== '/trial/' && import.meta.env.VITE_PUBLIC_TRIAL_LOGIN !== 'true') return
    const controller = new AbortController()
    // The deployer publishes only the explicitly shared trial accounts here.
    // Main-site credentials and service tokens never belong in this file.
    void fetch(appPath('/login-prefill.json'), { signal: controller.signal, cache: 'no-store', credentials: 'omit' })
      .then(async (response) => {
        if (!response.ok) return
        const presets = readPresets(await response.json())
        if (!presets.length) return
        if (!controller.signal.aborted) {
          if (!form.isFieldsTouched()) form.setFieldsValue({ username: presets[0].u, password: presets[0].p })
          setPublicPresets(presets)
          setPublicTrialLogin(true)
        }
      }).catch(() => { /* Normal login remains available if no public preset exists. */ })
    return () => controller.abort()
  }, [form])

  const fill = (a: { u: string; p: string }) => {
    if (loading || submitting.current === lifecycle.current?.signal) return
    form.setFieldsValue({ username: a.u === devAccounts[0]?.u ? '经办人' : a.u === devAccounts[1]?.u ? '复核人' : a.u, password: a.p })
    form.submit()
  }

  const fillDemoRole = async (role: 'operator' | 'reviewer') => {
    if (loading || submitting.current === lifecycle.current?.signal) return
    try {
      const response = await fetch(appPath('/api/auth/demo-prefill'), {
        method: 'POST', credentials: 'same-origin', cache: 'no-store',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ role }),
      })
      if (!response.ok) throw new Error('该演示角色暂不可用，请使用分配的账号登录。')
      const account = await response.json() as { username?: string; password?: string }
      if (!account.username || !account.password) throw new Error('该演示角色暂不可用，请使用分配的账号登录。')
      form.setFieldsValue({ username: account.username, password: account.password })
      form.submit()
    } catch (error) {
      message.warning(error instanceof Error ? error.message : '演示登录暂不可用，请使用分配的账号登录。')
    }
  }

  const devAccounts: PresetAccount[] = import.meta.env.DEV ? [
    { u: import.meta.env.VITE_DEV_MAKER_USERNAME || 'maker', p: import.meta.env.VITE_DEV_MAKER_PASSWORD || 'maker123', label: '经办人 Maker' },
    { u: import.meta.env.VITE_DEV_CHECKER_USERNAME || 'checker', p: import.meta.env.VITE_DEV_CHECKER_PASSWORD || 'checker123', label: '复核人 Checker' },
  ] : []
  const accounts: PresetAccount[] = publicPresets.length ? publicPresets : devAccounts

  const onSubmit = async (values: { username: string; password: string }) => {
    const signal = lifecycle.current?.signal
    if (!signal || signal.aborted || submitting.current === signal) return
    submitting.current = signal
    setLoading(true)
    try {
      if (!values.username || !values.password) {
        message.warning('请输入用户名和密码')
        return
      }
      const expert = expertAccountForLogin(values.username)
      const resp = await api.login(loginUsername(values.username, { maker: devAccounts[0]?.u, checker: devAccounts[1]?.u }), values.password, signal)
      if (signal.aborted) return
      setAuth(resp.access_token, resp.role, resp.display_name, resp.user_id)
      message.success(`欢迎，${accountDisplayName(resp.display_name, resp.role)}`)
      const redirect = (location.state as LocationState)?.redirect || (expert ? '/assistant' : '/dashboard')
      navigate(redirect, { replace: true })
    } catch {
      /* 错误已在拦截器统一提示 */
    } finally {
      if (submitting.current === signal) submitting.current = null
      if (!signal.aborted) setLoading(false)
    }
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'var(--bg)',
        padding: 24,
      }}
    >
      <Card style={{ width: 440, maxWidth: '100%', padding: '12px 8px', borderTop: '3px solid var(--primary)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginBottom: 24 }}>
          <img src={appPath('/brand/hsbc-masterbrand.svg')} width={111} height={30} alt="HSBC" style={{ flexShrink: 0 }} />
          <div>
            <h1 style={{ margin: 0, fontSize: 20, fontWeight: 500 }}>跨境汇通——信贷服务智审平台</h1>
            <p style={{ margin: '2px 0 0', color: 'var(--muted)', fontSize: 12 }}>
              贷款与担保 · 单据智能审核
            </p>
          </div>
        </div>

        {import.meta.env.VITE_DEMO_LOGIN_SHORTCUTS === 'true' && <div style={{ margin: '0 0 12px' }} aria-label="演示角色快捷登录">
          <Space wrap>
            <Button disabled={loading} onClick={() => void fillDemoRole('operator')}>经办人 Maker</Button>
            <Button disabled={loading} onClick={() => void fillDemoRole('reviewer')}>复核人 Checker</Button>
          </Space>
        </div>}

        <Form form={form} onFinish={onSubmit} disabled={loading}>
          <Form.Item name="username">
            <Input size="large" placeholder="用户名 / 经办人 / 复核人 / 审核专家甲、乙" autoComplete="username" prefix={<UserOutlined />} />
          </Form.Item>
          <Form.Item name="password">
            <Input.Password size="large" placeholder="密码" autoComplete="current-password" prefix={<LockOutlined />} />
          </Form.Item>
          <Button type="primary" size="large" block loading={loading} htmlType="submit">
            登 录
          </Button>
        </Form>

        <div style={{ marginTop: 18, fontSize: 12, color: 'var(--muted)' }}>
          <p style={{ margin: '0 0 8px' }}>{publicTrialLogin
            ? '试用账号已预填，点击下方角色直接登录。该账号由所有访问者共用。'
            : accounts.length ? '本地开发账号（点击角色直接登录）：' : '请使用本环境分配的账号和密码。'}</p>
          <Space wrap>
            {accounts.map((a) => (
              <Button key={a.u} disabled={loading} onClick={() => fill(a)}>
                {a.label}
              </Button>
            ))}
          </Space>
        </div>
        {import.meta.env.DEV && <div style={{ marginTop: 18, paddingTop: 14, borderTop: '1px solid var(--border)', fontSize: 12, color: 'var(--muted)' }}>
          <p style={{ margin: '0 0 8px' }}>专家协作登录</p>
          <Space wrap>{expertAccounts.map(account => <Button key={account.username} disabled={loading} onClick={() => {
            form.setFieldsValue({ username: account.name, password: '' })
            form.getFieldInstance('password')?.focus()
          }}>{account.name}</Button>)}</Space>
          <p style={{ margin: '8px 0 0', lineHeight: 1.7 }}>已开通审核专家甲、乙。选择身份并输入账号密码后，可在慧眼助手中打开受邀会话。其他专家为介绍展示。</p>
        </div>}
      </Card>
    </div>
  )
}
