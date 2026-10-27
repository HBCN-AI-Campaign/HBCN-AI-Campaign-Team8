import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Card, Drawer, Empty, Form, Input, Modal, Segmented, Space, Spin, Tag, Typography } from 'antd'
import { BookOutlined, CheckOutlined, EditOutlined, PlusOutlined, StarFilled, StarOutlined } from '@ant-design/icons'
import { collaborationApi } from './collaboration'
import type { LibrarySkill, SkillDetail, SkillInput } from './collaboration'
import './SkillPanel.css'

interface Props {
  open: boolean; onClose: () => void; selectedId?: string; taskCode: string
  disabled: boolean; onSelect: (id: string) => void; onChanged: () => Promise<void>
}
const failure = (cause: unknown) => cause instanceof Error ? cause.message : '技能操作失败，请重试'

export function SkillPanel({ open, onClose, selectedId, taskCode, disabled, onSelect, onChanged }: Props) {
  const { modal } = App.useApp()
  const [items, setItems] = useState<LibrarySkill[]>([])
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('全部')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [detail, setDetail] = useState<SkillDetail | null>(null)
  const [editing, setEditing] = useState<SkillDetail | 'new' | null>(null)
  const [revision, setRevision] = useState(0)
  const [exported, setExported] = useState<string | null>(null)
  const [form] = Form.useForm<SkillInput>()
  const scope = useRef(0)
  const mutationScope = useRef<number | null>(null)

  useEffect(() => {
    scope.current += 1
    setDetail(null); setEditing(null); setError(''); setBusy(false); setExported(null)
    return () => { scope.current += 1 }
  }, [open])

  useEffect(() => {
    if (!open) return
    let current = true
    setLoading(true); setError('')
    void collaborationApi.library().then((value) => { if (current) setItems(value) })
      .catch((cause) => { if (current) setError(failure(cause)) })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [open, revision])

  async function operate<T>(action: () => Promise<T>, accepted?: (result: T) => void) {
    const current = scope.current
    if (mutationScope.current === current) return false
    mutationScope.current = current
    setBusy(true); setError('')
    try {
      const result = await action()
      if (scope.current !== current) return false
      accepted?.(result)
      setRevision((value) => value + 1)
      await onChanged().catch(() => { if (scope.current === current) setError('操作已保存，但列表同步失败，请重新加载技能库。') })
      return scope.current === current
    } catch (cause) { if (scope.current === current) setError(failure(cause)); return false }
    finally {
      if (mutationScope.current === current) mutationScope.current = null
      if (scope.current === current) setBusy(false)
    }
  }

  async function inspect(id: string) {
    const current = scope.current
    setBusy(true); setError(''); setExported(null)
    try {
      const value = await collaborationApi.skill(id)
      if (current === scope.current) setDetail(value)
    } catch (cause) { if (current === scope.current) setError(failure(cause)) }
    finally { if (current === scope.current) setBusy(false) }
  }

  function edit(skill: SkillDetail | 'new') {
    form.resetFields()
    if (skill !== 'new') form.setFieldsValue(skill)
    setError(''); setExported(null); setEditing(skill)
  }

  function remove(skill: SkillDetail) {
    const current = scope.current
    modal.confirm({
      title: `删除技能「${skill.name}」？`, content: '删除后不能再选用此技能；已有聊天消息与回答会保留。',
      zIndex: 1200,
      okText: '确认删除技能', cancelText: '取消', okButtonProps: { danger: true },
      onOk: async () => {
        if (current !== scope.current) return
        const saved = await operate(() => collaborationApi.deleteSkill(skill.id, skill.revision!))
        if (saved) setDetail(null)
      },
    })
  }

  // Closed drawers must not mount the force-rendered editor into every chat.
  // Keep hooks above unconditional so closing still invalidates pending reads.
  if (!open) return null

  const filtered = items.filter((item) => {
    const matchesCategory = category === '全部' || (category === '内置' ? !item.can_edit : category === '我创建的' ? item.can_edit : item.installed)
    return matchesCategory && `${item.name} ${item.desc} ${item.owner}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())
  })
  const choose = (id: string) => { onSelect(id); setDetail(null); onClose() }
  const errorAlert = error ? <Alert type="error" showIcon message={error} action={<Button size="small" onClick={() => setRevision((value) => value + 1)}>重新加载</Button>} /> : null

  return <>
    <Drawer title="业务技能库" width="min(920px, 100vw)" open={open} onClose={onClose} className="hy-skill-panel">
      <div className="hy-skill-hero"><div><span className="hy-skill-eyebrow">SKILLS · 审核方法库</span><h2>把好方法，带进每一轮问答。</h2><p>选择一种审核方法，再描述你希望完成的工作。技能提供指引，材料仍由任务授权决定。</p></div><BookOutlined /></div>
      <Alert className="hy-skill-context" type="info" showIcon message={taskCode ? `材料上下文：${taskCode} · 仅使用你有权读取的任务材料` : '尚未关联任务：可以普通问答；需要核对单据时请先在顶部关联任务。'} description="选择技能不会自动发送，也不会覆盖输入框。没有问题时，可在输入框填入建议问题再发送。" />
      <div className="hy-skill-controls"><Input.Search aria-label="搜索技能" placeholder="搜索用途、技能名称或维护人" value={query} onChange={(event) => setQuery(event.target.value)} allowClear /><Button aria-label="新建技能" type="primary" icon={<PlusOutlined />} disabled={busy} onClick={() => edit('new')}>新建技能</Button></div>
      <Segmented aria-label="技能分类" options={['全部', '内置', '我的收藏', '我创建的']} value={category} onChange={setCategory} />
      <p className="hy-skill-count">{filtered.length} 项方法 · 内置技能只读，个人技能仅本人可见</p>
      {errorAlert}
      <Spin spinning={loading}>
        <div className="hy-skill-grid">{filtered.map((skill) => <Card key={skill.id} className={selectedId === skill.id ? 'hy-skill-card hy-skill-card-selected' : 'hy-skill-card'}>
          <div className="hy-skill-card-top"><span className="hy-skill-icon"><BookOutlined /></span><Tag color={skill.can_edit ? 'purple' : 'blue'}>{skill.can_edit ? '个人技能' : '项目内置'}</Tag></div>
          <h3>{skill.name}</h3><p className="hy-skill-desc">{skill.desc}</p>
          <small>{skill.owner} · v{skill.version}</small>
          <div className="hy-skill-card-actions"><Button aria-label={`查看 ${skill.name}`} onClick={() => void inspect(skill.id)} disabled={busy}>详情</Button><Button icon={selectedId === skill.id ? <CheckOutlined /> : undefined} type={selectedId === skill.id ? 'primary' : 'default'} disabled={disabled || busy} onClick={() => choose(skill.id)}>{selectedId === skill.id ? '已选择' : '使用此技能'}</Button></div>
          <Button className="hy-skill-bookmark" type="text" aria-label={`${skill.installed ? '移除收藏' : '收藏'} ${skill.name}`} icon={skill.installed ? <StarFilled /> : <StarOutlined />} disabled={busy} onClick={() => void operate(() => skill.installed && !skill.update_available ? collaborationApi.uninstallSkill(skill.id) : collaborationApi.installSkill(skill.id))}>{skill.update_available ? '更新收藏版本' : skill.installed ? '已收藏' : '收藏'}</Button>
        </Card>)}</div>
        {!loading && filtered.length === 0 && <Empty description={query ? '没有匹配技能，试试其他关键词' : '暂无技能；可以创建自己的审核方法'} />}
      </Spin>
    </Drawer>
    <Modal title={detail?.name || '技能详情'} aria-label={detail?.name || '技能详情'} zIndex={1100} open={Boolean(detail) && !editing} onCancel={() => { setDetail(null); setExported(null) }} width={740} footer={detail ? <Space wrap>
      {detail.can_edit && <><Button danger disabled={busy} onClick={() => remove(detail)}>删除技能</Button><Button icon={<EditOutlined />} disabled={busy} onClick={() => edit(detail)}>编辑技能</Button></>}
      <Button disabled={busy} onClick={() => void operate(() => collaborationApi.exportSkill(detail.id), (result) => setExported(result.content))}>导出 SKILL.md</Button>
      <Button type="primary" disabled={disabled || busy} onClick={() => choose(detail.id)}>使用此技能</Button>
    </Space> : null}>
      {errorAlert}
      {detail && <><p>{detail.desc}</p><Space wrap><Tag>{detail.can_edit ? '本人维护 · 私人' : '项目内置 · 只读'}</Tag><Tag>v{detail.version}</Tag><span>{detail.owner} · {detail.license}</span></Space><h4>执行指引</h4><pre className="hy-skill-instructions">{detail.instructions}</pre><Alert type="info" message="技能只提供方法，不授予新工具、材料访问或审批权限。共享会话的答复仍对成员可见。" /></>}
      {exported && <><h4>标准技能文本 · 可复制保存为 SKILL.md</h4><Typography.Paragraph copyable={{ text: exported }}><pre className="hy-skill-instructions">{exported}</pre></Typography.Paragraph></>}
    </Modal>
    <Modal title={editing === 'new' ? '新建个人技能' : '编辑个人技能'} aria-label={editing === 'new' ? '新建个人技能' : '编辑个人技能'} zIndex={1100} open={Boolean(editing)} onCancel={() => { if (!busy) setEditing(null) }} confirmLoading={busy} cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy} keyboard={!busy} okText="保存技能" cancelText="取消" width={740} forceRender onOk={() => form.submit()}>
      {errorAlert}<Alert type="info" message="仅本人可见。写清审核方法与输出要求；不要填 API 密钥、敏感客户信息或要求绕过权限。" />
      <Form form={form} disabled={busy} layout="vertical" className="hy-skill-form" onFinish={async (values) => {
        if (!editing) return
        const saved = await operate(() => editing === 'new' ? collaborationApi.createSkill(values) : collaborationApi.updateSkill((editing as SkillDetail).id, { ...values, revision: (editing as SkillDetail).revision! }), setDetail)
        if (saved) setEditing(null)
      }}>
        <Form.Item name="name" label="技能名称" rules={[{ required: true, whitespace: true, message: '请输入技能名称' }]}><Input maxLength={80} placeholder="例如：提款材料交叉核对" /></Form.Item>
        <Form.Item name="desc" label="用途说明" rules={[{ required: true, whitespace: true, message: '请输入用途说明' }]}><Input.TextArea rows={2} maxLength={1024} showCount placeholder="适合解决什么问题，需要哪些材料" /></Form.Item>
        <Form.Item name="instructions" label="执行指引" rules={[{ required: true, whitespace: true, message: '请输入执行指引' }]}><Input.TextArea rows={9} maxLength={12000} showCount placeholder={'说明核对步骤、需要引用的证据和预期输出。\n例如：逐项对比提款通知与授信函的币种和金额，标明差异与人工复核点；材料缺失时明确说明。'} /></Form.Item>
      </Form>
    </Modal>
  </>
}
