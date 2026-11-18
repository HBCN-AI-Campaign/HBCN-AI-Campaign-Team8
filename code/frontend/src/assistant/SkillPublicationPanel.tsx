import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Collapse, Empty, Input, Space, Spin, Tag } from 'antd'
import { useAuthStore } from '@/stores/auth'
import { collaborationApi, type SkillPublicationList } from './collaboration'

const statusText = { pending: '待审批', approved: '已批准', rejected: '已退回' }

/** Publication records are frozen snapshots, independent of personal edits. */
export function SkillPublicationPanel({ revision, onChanged }: { revision: number; onChanged: () => Promise<void> }) {
  const role = useAuthStore(state => state.role)
  const userId = useAuthStore(state => state.userId)
  const [data, setData] = useState<SkillPublicationList | null>(null)
  const [expanded, setExpanded] = useState(false)
  const [reload, setReload] = useState(0)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [reasons, setReasons] = useState<Record<string, string>>({})
  const scope = useRef(0)
  const activeMutation = useRef(false)
  const identity = useRef('')
  useEffect(() => {
    const current = ++scope.current
    const nextIdentity = `${role}:${userId}`
    if (identity.current !== nextIdentity) { identity.current = nextIdentity; setData(null); setExpanded(false); setReasons({}) }
    setLoading(true); setError('')
    void collaborationApi.skillPublications().then(value => {
      if (current === scope.current) setData(value)
    }).catch(cause => { if (current === scope.current) setError(cause instanceof Error ? cause.message : '技能发布记录读取失败') })
      .finally(() => { if (current === scope.current) setLoading(false) })
    return () => { scope.current++ }
  }, [revision, reload, role, userId])
  async function review(id: string, decision: 'approved' | 'rejected') {
    if (activeMutation.current) return
    const reason = (reasons[id] || '').trim()
    if (decision === 'rejected' && !reason) { setError('请填写退回原因'); return }
    activeMutation.current = true
    const current = scope.current
    setBusy(id); setError('')
    try {
      const reviewed = await collaborationApi.reviewSkillPublication(id, decision, reason)
      if (current !== scope.current) return
      setData(value => value ? { ...value, items: value.items.map(item => item.id === id ? reviewed : item),
        pending_count: Math.max(0, value.pending_count - 1) } : value)
      try { await onChanged() }
      catch { if (current === scope.current) setError('审批已保存，技能列表同步失败；请刷新技能库。'); return }
      if (current === scope.current) setReload(value => value + 1)
    } catch (cause) {
      if (current === scope.current) setError(cause instanceof Error ? cause.message : '技能审批失败，请重试')
    } finally {
      activeMutation.current = false
      setBusy('')
    }
  }
  return <section aria-label="技能发布审批" style={{ marginBlock: 12 }}>
    <Space wrap>
      <Button onClick={() => setExpanded(value => !value)} aria-expanded={expanded}>
        {role === 'reviewer' ? '技能审批' : '我的发布申请'}（待审 {data?.pending_count ?? '—'}）
      </Button>
      <Button size="small" disabled={!!busy || loading} onClick={() => setReload(value => value + 1)}>刷新发布记录</Button>
    </Space>
    {error && <Alert type="error" showIcon message={error} style={{ marginTop: 8 }} />}
    {expanded && <Spin spinning={loading}><Collapse style={{ marginTop: 8 }} items={(data?.items ?? []).map(item => ({
      key: item.id,
      label: <span>{item.name} · 第{item.revision}版 <Tag color={item.status === 'pending' ? 'orange' : item.status === 'approved' ? 'green' : undefined}>{statusText[item.status]}</Tag></span>,
      children: <div aria-label={`发布申请：${item.id}`}>
        <p>申请人：{item.submitter_name} · {new Date(item.created_at).toLocaleString('zh-CN')}</p>
        <p>{item.desc}</p>
        <p style={{ overflowWrap: 'anywhere' }}>冻结版本：{item.revision} · SHA256：{item.content_sha256}</p>
        <pre className="hy-skill-instructions">{item.instructions}</pre>
        {item.reviewer_name && <p>审批人：{item.reviewer_name}{item.decided_at ? ` · ${new Date(item.decided_at).toLocaleString('zh-CN')}` : ''}</p>}
        {item.review_reason && <p>审批说明：{item.review_reason}</p>}
        {item.public_skill_id && <p>已进入公共技能库，可在公共技能库中收藏或选用。</p>}
        {role === 'reviewer' && data?.can_review && item.can_review && item.status === 'pending' && <>
          <Input.TextArea aria-label={`退回原因：${item.name}`} value={reasons[item.id] || ''} maxLength={1000} placeholder="退回时请说明修改建议" onChange={event => setReasons(values => ({ ...values, [item.id]: event.target.value }))} />
          <Space style={{ marginTop: 8 }}>
            <Button type="primary" loading={busy === item.id} disabled={!!busy} onClick={() => void review(item.id, 'approved')}>批准发布</Button>
            <Button danger disabled={!!busy} onClick={() => void review(item.id, 'rejected')}>退回申请</Button>
          </Space>
        </>}
        {role === 'reviewer' && !item.can_review && item.status === 'pending' && <p>此申请不可由当前账号审批；申请人不能审批自己的申请。</p>}
      </div>,
    }))} />{!loading && data && !data.items.length && <Empty description="暂无技能发布申请" />}</Spin>}
  </section>
}
