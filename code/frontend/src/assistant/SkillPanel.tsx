import { AssistantLibrarySurface as Drawer } from './AssistantLibrarySurface'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Alert, App, Button, Collapse,  Empty, Form, Input, Modal, Segmented, Space, Spin, Tag, Typography } from 'antd'
import { TranslationOutlined, ReadOutlined, FileTextOutlined, MailOutlined, MessageOutlined, SafetyCertificateOutlined, EditOutlined, PlusOutlined, StarFilled, StarOutlined } from '@ant-design/icons'
import { collaborationApi } from './collaboration'
import type { LibrarySkill, SkillDetail, SkillInput } from './collaboration'
import type {AssistantSkill} from './types'
import './SkillPanel.css'
import { SkillPublicationPanel } from './SkillPublicationPanel'

interface Props {
  open: boolean; inline?: boolean; onClose: () => void; selectedId?: string; taskCode?: string
  disabled: boolean; onSelect: (id: string,skill?:AssistantSkill) => void; onChanged: () => Promise<void>
}
const skillIcons:Record<string,ReactNode>={'term-explain':<ReadOutlined/>, 'business-translate':<TranslationOutlined/>, 'document-summary':<FileTextOutlined/>, 'email-polish':<MailOutlined/>, 'meeting-notes':<MessageOutlined/>}
const failure = (cause: unknown) => cause instanceof Error ? cause.message : '技能操作失败，请重试'

export function SkillPanel({ open, inline = false, onClose, selectedId, disabled, onSelect, onChanged }: Props) {
  const { modal, message } = App.useApp()
  const [items, setItems] = useState<LibrarySkill[]>([])
  const [query, setQuery] = useState('')
  const [expanded, setExpanded] = useState<string[]>([])
  const [library, setLibrary] = useState('我的技能')
  const [category, setCategory] = useState('全部')
  const [loading, setLoading] = useState(false)
  const [catalogLoaded, setCatalogLoaded] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [failedDetailId, setFailedDetailId] = useState<string | null>(null)
  const [detail, setDetail] = useState<SkillDetail | null>(null)
  const [editing, setEditing] = useState<SkillDetail | 'new' | null>(null)
  const [revision, setRevision] = useState(0)
  const [exported, setExported] = useState<{skillId:string;content:string} | null>(null)
  const [copying, setCopying] = useState(false)
  const [draftRequest, setDraftRequest] = useState('')
  const [form] = Form.useForm<SkillInput>()
  const scope = useRef(0)
  const mutationScope = useRef<number | null>(null)
  const detailRequest=useRef(0)

  useEffect(() => {
    scope.current += 1;detailRequest.current++
    setDetail(null); setEditing(null); setError(''); setFailedDetailId(null); setBusy(false); setExported(null); setExpanded([])
    return () => { scope.current += 1 }
  }, [open])

  useEffect(() => {
    if (!open) return
    let current = true
    setLoading(true); setError(''); setCatalogLoaded(false)
    void collaborationApi.library().then((value) => { if (current) { setItems([...value].sort((a,b)=>(a.category==='office'?0:1)-(b.category==='office'?0:1)||(a.order??100)-(b.order??100))); setCatalogLoaded(true) } })
      .catch((cause) => { if (current) setError(failure(cause)) })
      .finally(() => { if (current) setLoading(false) })
    return () => { current = false }
  }, [open, revision])

  async function operate<T>(action: () => Promise<T>, accepted?: (result: T) => void, refresh = true) {
    const current = scope.current
    if (mutationScope.current === current) return false
    mutationScope.current = current
    setBusy(true); setError(''); setFailedDetailId(null)
    try {
      const result = await action()
      if (scope.current !== current) return false
      accepted?.(result)
      if(refresh){
        setRevision((value) => value + 1)
        await onChanged().catch(() => { if (scope.current === current) setError('操作已保存，但列表同步失败，请重新加载技能库。') })
      }
      return scope.current === current
    } catch (cause) { if (scope.current === current) setError(failure(cause)); return false }
    finally {
      if (mutationScope.current === current) mutationScope.current = null
      if (scope.current === current) setBusy(false)
    }
  }

  async function inspect(id: string) {
    const current = scope.current
    const request=++detailRequest.current
    setBusy(true); setError(''); setFailedDetailId(null); setExported(null)
    try {
      const value = await collaborationApi.skill(id)
      if (current === scope.current&&request===detailRequest.current) setDetail(value)
    } catch (cause) { if (current === scope.current&&request===detailRequest.current) {setFailedDetailId(id);setError(failure(cause))} }
    finally { if (current === scope.current&&request===detailRequest.current) setBusy(false) }
  }

  function edit(skill: SkillDetail | 'new') {
    form.resetFields()
    if (skill !== 'new') form.setFieldsValue({name:skill.name, desc:skill.desc, instructions:skill.instructions})
    const copy = skill !== 'new' && !skill.editable
    if (copy) form.setFieldValue('name', `${skill.name}（个人版）`.slice(0, 80))
    setCopying(copy); setDraftRequest('')
    setError(''); setExported(null); setEditing(skill)
  }

  function cancelEdit(){
    if(busy)return
    const values=form.getFieldsValue()
    const changed=editing==='new'?Object.values(values).some(value=>Boolean(value?.trim())):editing&&(['name','desc','instructions'] as const).some(key=>values[key]!==editing[key])
    if(!changed){setEditing(null);return}
    modal.confirm({title:'放弃未保存的技能修改？',okText:'放弃修改',cancelText:'继续编辑',zIndex:1200,onOk:()=>setEditing(null)})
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
    if (library === '我的技能' ? !item.editable && !item.installed : item.editable) return false
    const matchesCategory = category === '全部' || (category === '办公常用' ? item.category==='office' : category === '业务审核' ? !item.editable && item.category!=='office' : category === '我创建的' ? item.editable : item.installed)
    return matchesCategory && `${item.name} ${item.desc} ${item.owner}`.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())
  })
  const choose = (id: string) => { onSelect(id,items.find(item=>item.id===id)); setDetail(null); onClose() }
  const errorAlert = error ? <Alert type="error" showIcon message={error} action={<Button size="small" onClick={() => {if(failedDetailId)void inspect(failedDetailId);else setRevision((value) => value + 1)}}>重新加载</Button>} /> : null

  return <>
    <Drawer inline={inline} title="技能库" width="min(520px, 100vw)" open={open} onClose={onClose} className="hy-skill-panel">
      <div className="hy-skill-controls"><Input.Search aria-label="搜索技能" placeholder="搜索用途、技能名称或维护人" value={query} onChange={(event) => setQuery(event.target.value)} allowClear /><Button aria-label="新建技能" type="primary" icon={<PlusOutlined />} disabled={busy} onClick={() => edit('new')}>新建技能</Button></div>
      <SkillPublicationPanel revision={revision} onChanged={async () => { await onChanged(); setRevision(value => value + 1) }} />
      <Segmented aria-label="技能库范围" options={['我的技能', '公共技能库']} value={library} onChange={(value)=>{setLibrary(value);setCategory('全部');setExpanded([]);setDetail(null);detailRequest.current++;setFailedDetailId(null);setError('');if(mutationScope.current!==scope.current)setBusy(false)}} />
      <Segmented aria-label="技能分类" options={library==='我的技能'?['全部', '我的收藏', '我创建的']:['全部', '办公常用', '业务审核']} value={category} onChange={setCategory} />
      <p className="hy-skill-count">{catalogLoaded ? filtered.length : '—'} 个技能 · {library==='我的技能'?'个人版本和收藏的公共技能':'修改后保存为个人版本'}</p>
      {errorAlert}
      <Spin spinning={loading}>
        <Collapse className="hy-skill-list" accordion size="small" bordered={false} activeKey={expanded}
          onChange={(keys) => { const next=Array.isArray(keys)?keys:[keys]; setExpanded(next.map(String)); if(next.length) void inspect(String(next[0])); }}
          items={filtered.map((item) => ({key:item.id,
            label:<div className="hy-skill-row"><span className={`hy-skill-icon-tile ${item.category==='office'?'office':'review'}`}>{skillIcons[item.id]||<SafetyCertificateOutlined/>}</span><div><strong>{item.name}</strong><span>{item.desc}</span></div></div>,
            extra:<Button size="small" type={selectedId===item.id?'primary':'default'} aria-label={'选用 '+item.name} disabled={disabled||busy} onClick={(event)=>{event.stopPropagation();choose(item.id)}}>{selectedId===item.id?'已选':'选用'}</Button>,
            children:<div className="hy-skill-inline" aria-label={'详情：'+item.name}>
              {detail?.id===item.id ? <>
                <pre className="hy-skill-instructions">{detail.instructions}</pre>
                <div className="hy-skill-origin">{detail.reference_url&&<a href={detail.reference_url} target="_blank" rel="noreferrer">参考来源 ↗</a>}<span> · {detail.version}</span>{item.update_available&&<Tag color="blue">有更新</Tag>}</div>
                <Space wrap size={4}>
                  <Button size="small" type="text" aria-label={item.installed?'取消收藏':'收藏'} icon={item.installed?<StarFilled/>:<StarOutlined/>} disabled={busy} onClick={()=>void operate(()=>item.installed?collaborationApi.uninstallSkill(item.id):collaborationApi.installSkill(item.id))}>{item.installed?'取消收藏':'收藏'}</Button>
                  <Button size="small" type="text" icon={<EditOutlined/>} disabled={busy} onClick={()=>edit(detail)}>{detail.editable?'编辑':'修改为个人版'}</Button>
                  {detail.editable&&<Button size="small" type="text" danger disabled={busy} onClick={()=>remove(detail)}>删除</Button>}
                  {detail.editable && <Button size="small" disabled={busy || !detail.revision} onClick={() => void operate(() => collaborationApi.submitSkillPublication(detail.id, detail.revision!), result => { void message.success(result.status === 'approved' ? '本版本已获批准，可在公共技能库中选用。' : '本版本已提交审批；后续个人修改不会改变申请内容。') })}>申请发布到公共技能库</Button>}
                  <Button size="small" type="text" disabled={busy} onClick={()=>void operate(()=>collaborationApi.exportSkill(item.id),(result)=>setExported({skillId:item.id,content:result.content}))}>导出 SKILL.md</Button>
                </Space>
                {exported?.skillId===item.id&&<><Button size="small" onClick={()=>{const url=URL.createObjectURL(new Blob([exported.content],{type:'text/markdown;charset=utf-8'}));const link=document.createElement('a');link.href=url;link.download='SKILL.md';link.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}}>下载 SKILL.md</Button><Typography.Paragraph copyable={{text:exported.content}}><pre className="hy-skill-instructions">{exported.content}</pre></Typography.Paragraph></>}
              </>:<Spin size="small"/>}
            </div>
          }))}/>
        {catalogLoaded && !loading && !error && filtered.length === 0 && <Empty description={query ? '没有匹配技能，试试其他关键词' : '暂无技能；可以创建自己的办公或审核方法'} />}
      </Spin>
    </Drawer>
    <Modal className="hy-skill-editor-modal" title={copying?'创建个人副本':editing === 'new' ? '新建个人技能' : '编辑个人技能'} aria-label={copying?'创建个人副本':editing === 'new' ? '新建个人技能' : '编辑个人技能'} zIndex={1100} open={Boolean(editing)} onCancel={cancelEdit} confirmLoading={busy} cancelButtonProps={{ disabled: busy }} closable={!busy} maskClosable={!busy} keyboard={!busy} okText="保存技能" cancelText="取消" width={740} forceRender onOk={() => form.submit()}>
      {errorAlert}
      {copying&&<Alert type="info" message="保存后仅你可见，公共技能和其他人的收藏不受影响。" />}
      <Space.Compact style={{width:'100%',marginBlock:'12px'}}><Input aria-label="技能编写需求" value={draftRequest} disabled={busy} onChange={event=>setDraftRequest(event.target.value)} placeholder="告诉 AI 这个技能要做什么，或怎样改进现有指引" maxLength={2000}/><Button loading={busy} disabled={!draftRequest.trim()} onClick={()=>void operate(()=>collaborationApi.draftSkill(draftRequest,form.getFieldsValue()),value=>form.setFieldsValue(value),false)}>让 AI 帮我写</Button></Space.Compact>
      <Form form={form} disabled={busy} layout="vertical" className="hy-skill-form" onFinish={async (values) => {
        if (!editing) return
        let savedId:string|undefined
        const saved = await operate(() => editing === 'new' || copying ? collaborationApi.createSkill(values) : collaborationApi.updateSkill((editing as SkillDetail).id, { ...values, revision: (editing as SkillDetail).revision! }), (value) => { savedId=value.id;setLibrary('我的技能');setCategory('全部');setDetail(null);setExpanded([value.id]) })
        // Mutation receipts omit instructions. Read the saved detail before displaying or editing it.
        if (saved) {setEditing(null);if(savedId)void inspect(savedId)}
      }}>
        <Form.Item name="name" label="技能名称" rules={[{ required: true, whitespace: true, message: '请输入技能名称' }]}><Input maxLength={80} placeholder="例如：提款材料交叉核对" /></Form.Item>
        <Form.Item name="desc" label="用途说明" rules={[{ required: true, whitespace: true, message: '请输入用途说明' }]}><Input.TextArea rows={2} maxLength={1024} showCount placeholder="适合解决什么问题，需要哪些材料" /></Form.Item>
        <Form.Item name="instructions" label="执行指引" rules={[{ required: true, whitespace: true, message: '请输入执行指引' }]}><Input.TextArea rows={9} maxLength={12000} showCount placeholder={'说明核对步骤、需要引用的证据和预期输出。\n例如：逐项对比提款通知与授信函的币种和金额，标明差异与人工复核点；材料缺失时明确说明。'} /></Form.Item>
      </Form>
    </Modal>
  </>
}
