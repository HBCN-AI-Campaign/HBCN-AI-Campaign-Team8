import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuthStore } from '@/stores/auth'

// Local light-workbench handoff: retain the existing JWT and auth store.
// The token travels only in a source-checked browser message, never in a URL.
export default function LightSessionBridge() {
  const navigate = useNavigate()
  const [error, setError] = useState('正在连接贷款会话…')
  useEffect(() => {
    if (!import.meta.env.DEV || window.location.origin !== 'http://127.0.0.1:5193' || !window.opener) {
      setError('请从本地轻工作台进入，或在贷款站直接登录。')
      return
    }
    const parent = window.opener
    let used = false
    const receive = async (event: MessageEvent) => {
      if (used || event.origin !== 'http://127.0.0.1:5190' || event.source !== parent || event.data?.kind !== 'light-loan-session') return
      const { token, role, displayName, userId, path } = event.data
      if (typeof token !== 'string' || !token || !['operator', 'reviewer'].includes(role) || typeof displayName !== 'string' || typeof userId !== 'number' || typeof path !== 'string' || !/^\/(dashboard|tasks\/[^/?#]+)$/.test(path)) return
      used = true
      try {
        const response = await fetch('/api/auth/me', { headers: { Authorization: `Bearer ${token}` } })
        if (!response.ok) throw new Error('登录已失效，请重新登录。')
        const identity = await response.json()
        if (identity.role !== role || identity.user_id !== userId) throw new Error('登录身份不一致，请重新登录。')
        useAuthStore.getState().setAuth(token, identity.role, identity.display_name || displayName, identity.user_id)
        navigate(path, { replace: true })
      } catch (failure) {
        useAuthStore.getState().logout()
        setError(failure instanceof Error ? failure.message : '无法验证登录状态。')
      }
    }
    window.addEventListener('message', receive)
    parent.postMessage({ kind: 'light-loan-ready' }, 'http://127.0.0.1:5190')
    return () => window.removeEventListener('message', receive)
  }, [navigate])
  return <div style={{ padding: 40 }}>{error}</div>
}
