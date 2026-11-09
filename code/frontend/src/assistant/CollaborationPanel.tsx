import { AssistantLibrarySurface as Drawer } from './AssistantLibrarySurface'
import {avatarFor} from './avatar'
import { useEffect, useRef, useState } from 'react'
import { Alert, App, Avatar, Button, Empty, Form, Input, List, Modal, Spin, Tag, Tooltip } from 'antd'
import { EditOutlined, TeamOutlined } from '@ant-design/icons'
import { collaborationApi } from './collaboration'
import type { Expert } from './collaboration'
import type { AssistantSession } from './types'
import { accountDisplayName } from '@/accountLabels'
import { expertShowcase } from './expertShowcase'
import { useAuthStore } from '@/stores/auth'

interface Props {
  open: boolean; onClose: () => void; session: AssistantSession | undefined
  onChanged: () => Promise<void>; context: string
  showShowcase?: boolean; inline?: boolean
}

// Role references from the HTML; saved personal profiles always take precedence.
const profileTemplates = [
  {
    name: '跨境融资', specialty: '跨境融资 · 授信条款解读',
    bio: '核对授信函、贷款合同和提款通知中的金额、币种、期限与利率，梳理提款条件、资金用途和支付安排。适合一起讨论条款差异及需要补充的材料。',
    tags: ['授信', '跨境融资', '条款解读'],
  },
  {
    name: '贸易单据', specialty: '贸易金融 · 单据交叉核对',
    bio: '交叉核对贸易合同、发票、装箱单和提单，关注交易主体、货物、金额、数量及装运日期。适合一起讨论分批装运、拆分发票和贸易背景材料是否对应。',
    tags: ['发票', '提单', '合同', '贸易背景'],
  },
  {
    name: '合规法规', specialty: '合规审查 · 制度与法规适用',
    bio: '梳理客户身份、受益所有人及交易地区相关疑点，核对行内制度和法规的适用范围。适合一起讨论规则解释、资料缺口，以及需要向知识库或北大法宝查证的依据。',
    tags: ['合规', '法规', '客户识别'],
  },
]

function directoryProfile(expert: Expert) {
  const maintained = Boolean(expert.specialty || expert.bio || expert.tags.length)
  const name = accountDisplayName(expert.name)
  const reference = profileTemplates[name === '审核专家甲' ? 1 : name === '审核专家乙' ? 2 : 0]
  return {
    ...expert,
    name,
    specialty: maintained ? expert.specialty || '审核协作' : reference.specialty,
    bio: maintained ? expert.bio : reference.bio,
    tags: maintained ? expert.tags : reference.tags,
    maintained,
  }
}

export function CollaborationPanel({ open, onClose, session, onChanged, context, showShowcase = true, inline = false }: Props) {
  const { modal, message } = App.useApp()
  const canEditProfile = useAuthStore(state => state.role) === 'reviewer'
  const [experts, setExperts] = useState<Expert[]>([])
  const [searchResults, setSearchResults] = useState<Expert[]>([])
  const [searching, setSearching] = useState(false)
  const [query, setQuery] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(false)
  const [editing, setEditing] = useState(false)
  const [profileLoading, setProfileLoading] = useState(false)
  const [revision, setRevision] = useState(0)
  const scope = useRef(0)
  const [form] = Form.useForm<{ specialty: string; bio: string; tags: string }>()
  const id = session?.id

  useEffect(() => {
    scope.current += 1
    setEditing(false); setProfileLoading(false); setQuery(''); setBusy(false)
    return () => { scope.current += 1 }
  }, [open, id])

  useEffect(() => {
    if (!open) return
    let current = true
    setLoading(true); setError(''); setExperts([])
    const timer = setTimeout(() => {
      void collaborationApi.experts(id).then((directory) => {
        if (current) setExperts(directory)
      }).catch((cause: unknown) => { if (current) setError(cause instanceof Error ? cause.message : '目录读取失败') })
        .finally(() => { if (current) setLoading(false) })
    }, 0)
    return () => { current = false; clearTimeout(timer) }
  }, [open, id, revision])

  useEffect(() => {
    setSearchResults([]); setSearching(false)
    if (!open || !query.trim()) return
    let current = true
    setSearching(true); setError('')
    const timer = setTimeout(() => {
      void collaborationApi.experts(id, query.trim()).then(result => {
        if (current) setSearchResults(result)
      }).catch((cause: unknown) => { if (current) setError(cause instanceof Error ? cause.message : '搜索失败') })
        .finally(() => { if (current) setSearching(false) })
    }, 250)
    return () => { current = false; clearTimeout(timer) }
  }, [open, id, query, revision])

  async function change(operation: () => Promise<unknown>) {
    const current = scope.current
    setBusy(true); setError('')
    try {
      await operation()
      if (current !== scope.current) return false
      setRevision((value) => value + 1)
      if (id) await onChanged()
      return current === scope.current
    }
    catch (cause) { if (current === scope.current) setError(cause instanceof Error ? cause.message : '操作失败'); return false }
    finally { if (current === scope.current) setBusy(false) }
  }

  const directory = [...new Map([...experts, ...searchResults].map(expert => [expert.user_id, expert])).values()].map(directoryProfile)
  const search = query.trim().toLocaleLowerCase()
  const visible = directory.filter(expert => [expert.name, expert.specialty, expert.bio, ...expert.tags].join(' ').toLocaleLowerCase().includes(search))
  const visibleShowcase = showShowcase ? expertShowcase.filter(expert => [expert.name, expert.specialty, expert.bio, ...expert.tags].join(' ').toLocaleLowerCase().includes(search)) : []
  const recommended = directory.filter((expert) => expert.maintained && !expert.joined && !expert.is_self && expert.tags.some((tag) => context.includes(tag))).slice(0, 3)
  const inviteReason = (expert: Expert) => expert.joined ? '对方已加入当前会话'
    : !session?.task_code ? '先关联审核任务，再邀请同事加入会话'
    : !session.can_manage ? '只有会话创建人可以邀请成员'
    : busy ? '正在处理，请稍候' : ''
  async function editProfile() {
    const current = scope.current
    setProfileLoading(true); setError('')
    try {
      const mine = await collaborationApi.myProfile()
      if (current !== scope.current) return
      const self = experts.find(expert => expert.is_self)
      const initial = mine.specialty || mine.bio || mine.tags.length ? mine : self ? directoryProfile(self) : profileTemplates[0]
      form.setFieldsValue({ specialty: initial.specialty, bio: initial.bio, tags: initial.tags.join('，') })
      setEditing(true)
    } catch (cause) {
      if (current === scope.current) setError(cause instanceof Error ? cause.message : '本人资料读取失败')
    } finally { if (current === scope.current) setProfileLoading(false) }
  }
  const invite = (expert: Expert) => {
    const current = scope.current
    return modal.confirm({
    title: `邀请 ${expert.name} 加入当前审核会话？`,
    content: <><p>对方将能阅读当前会话的完整历史，并参与之后的讨论和 AI 问答。</p><p>任务：{session?.task_code}。材料仍按主站任务权限校验；加入会话不授予审批权。</p></>,
    okText: '确认共享并邀请', cancelText: '取消',
    onOk: async () => {if(current!==scope.current)return; if(await change(()=>collaborationApi.invite(id!,expert.user_id))) message.success(`${expert.name} 已加入会话`)},
    })
  }
  return <>
    <Drawer inline={inline} className="hy-collaboration-drawer" title={<><TeamOutlined /> 专家库</>} width="min(520px, 100vw)" open={open} onClose={onClose}>
      {error && <Alert type="error" showIcon message={error} action={<Button size="small" onClick={() => setRevision(value => value + 1)}>重新加载</Button>} />}
          <div className="hy-expert-directory-header">
            <div><strong>按专长找到协作同事</strong><p>已开通账号可邀请讨论；更多专业方向可浏览下方专家介绍。</p></div>
            {canEditProfile && <Button icon={<EditOutlined />} disabled={busy} loading={profileLoading} onClick={() => void editProfile()}>我的资料</Button>}
          </div>
          <Input.Search aria-label="搜索专家" placeholder="搜索姓名、专业方向或技能标签" maxLength={128} value={query} onChange={(event) => setQuery(event.target.value)} allowClear />
          <div className="hy-collab-results" role="region" aria-label="专家搜索结果" tabIndex={0}>
            <Spin spinning={loading || searching}>
              {recommended.length > 0 && !query && <Alert className="hy-directory-note" type="info" showIcon message="与当前讨论匹配的专家"
                description={<>{recommended.map((expert) => <Tag key={expert.user_id}>{expert.name} · {expert.tags.join(' / ')}</Tag>)}</>} />}
              {(visible.length > 0 || visibleShowcase.length === 0) && <List dataSource={visible} locale={{ emptyText: error ? '专家目录暂不可用，请重新加载' : <Empty description={loading || searching ? '正在搜索专家' : '暂无匹配的协作同事'} /> }} renderItem={(expert) => <List.Item>
                <div className="hy-expert-card">
                  <div className="hy-expert-heading"><Avatar className="hy-expert-avatar" shape="square" size={52} src={avatarFor(expert.user_id)}/><div className="hy-expert-identity"><strong>{expert.name}{expert.is_self&&<Tag>你</Tag>}</strong><span>{expert.specialty}</span></div>{expert.is_self ? <Button size="small" icon={<EditOutlined />} disabled={busy} loading={profileLoading} onClick={() => void editProfile()}>编辑资料</Button> : <Tooltip title={inviteReason(expert) || '邀请后可共同查看会话、发言和向 AI 提问'}><span><Button size="small" disabled={Boolean(inviteReason(expert))} onClick={()=>invite(expert)}>{expert.joined?'已在会话':'邀请加入'}</Button></span></Tooltip>}</div>
                  <div className="hy-expert-profile-origin"><Tag>{expert.maintained ? '本人资料' : '参考分工 · 待本人确认'}</Tag></div>
                  {expert.bio && <p>{expert.bio}</p>}
                  {expert.tags.length > 0 && <div className="hy-expert-tags">{expert.tags.map(tag=><Tag key={tag}>{tag}</Tag>)}</div>}
                </div>
              </List.Item>} />}
            </Spin>
            {visibleShowcase.length > 0 && <>
              <div className="hy-expert-showcase-heading"><strong>更多专业方向</strong><span>以下为展示资料</span></div>
              <List dataSource={visibleShowcase} rowKey="key" renderItem={expert => <List.Item>
                <div className="hy-expert-card">
                  <div className="hy-expert-heading"><Avatar className="hy-expert-avatar" shape="square" size={52} src={avatarFor(expert.avatarSeed)} /><div className="hy-expert-identity"><strong>{expert.name}</strong><span>{expert.specialty}</span></div><Tag className="hy-expert-showcase-label">展示资料</Tag></div>
                  <p>{expert.bio}</p>
                  <div className="hy-expert-tags">{expert.tags.map(tag => <Tag key={tag}>{tag}</Tag>)}</div>
                </div>
              </List.Item>} />
            </>}
          </div>
          <div className="hy-collab-footer">
            {!session?.task_code && <Alert type="info" message="共享前请新建并关联审核任务；普通问答保持个人会话。" />}
            {session?.task_code && !session.can_manage && <Alert type="info" message="可浏览协作同事；邀请成员请由当前会话创建人操作。" />}
          </div>
    </Drawer>
    <Modal className="hy-expert-profile-modal" title="我的专业资料" forceRender open={editing} onCancel={() => {if(!busy)setEditing(false)}} confirmLoading={busy} cancelButtonProps={{disabled:busy}} closable={!busy} maskClosable={!busy} keyboard={!busy} okText="保存资料" cancelText="取消" onOk={async () => {
      const values = await form.validateFields()
      const saved = await change(() => collaborationApi.profile({ specialty: values.specialty || '', bio: values.bio || '', tags: (values.tags || '').split(/[,，]/).map((tag) => tag.trim()).filter(Boolean) }))
      if (saved) { setEditing(false); message.success('专业资料已保存，专家库已更新') }
    }}>
      {error && <Alert type="error" showIcon message={error} />}
      <div className="hy-expert-profile-templates">
        <strong>快速填写</strong>
        <p>选用专业介绍模板，再按你的实际经验修改。点击保存后会展示给同事。</p>
        <div>{profileTemplates.map(template => <Button key={template.name} size="small" disabled={busy} onClick={() => form.setFieldsValue({ specialty: template.specialty, bio: template.bio, tags: template.tags.join('，') })}>{template.name}</Button>)}</div>
      </div>
      <Form form={form} disabled={busy} layout="vertical"><Form.Item name="specialty" label="专业方向"><Input maxLength={128} placeholder="例如：跨境融资 · 授信条款解读" /></Form.Item><Form.Item name="bio" label="个人介绍"><Input.TextArea rows={5} maxLength={1000} showCount placeholder="介绍你熟悉的业务、擅长处理的问题，以及可以提供的协作。" /></Form.Item><Form.Item name="tags" label="擅长标签（逗号分隔，最多 8 项）" rules={[{ validator: (_, value: string) => (value || '').split(/[,，]/).filter((tag) => tag.trim()).length <= 8 ? Promise.resolve() : Promise.reject(new Error('最多填写 8 项')) }]}><Input maxLength={320} placeholder="例如：授信，跨境融资，条款解读" /></Form.Item></Form>
    </Modal>
  </>
}
