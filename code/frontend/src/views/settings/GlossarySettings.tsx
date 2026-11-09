import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Descriptions, Drawer, Form, Input, List, Space, Table, Tag, Typography } from 'antd'
import { glossaryHistory, listGlossary, saveGlossary, citationUrl, type GlossaryEntry, type GlossaryHistory } from './glossaryApi'
import './GlossarySettings.css'

export default function GlossarySettings() {
  const { message } = App.useApp()
  const [rows, setRows] = useState<GlossaryEntry[]>([])
  const [q, setQ] = useState('')
  const [canEdit, setCanEdit] = useState(false)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState<GlossaryEntry | null>(null)
  const [history, setHistory] = useState<GlossaryHistory[] | null>(null)
  const [historyError, setHistoryError] = useState('')
  const [saving, setSaving] = useState(false)
  const detailId = useRef<string | null>(null)
  const [form] = Form.useForm<{ user_note: string; aliases: string }>()
  async function load() {
    setLoading(true); setError('')
    try { const result = await listGlossary(); setRows(result.terms); setCanEdit(result.can_edit) }
    catch { setRows([]); setError('术语加载失败，请重试') }
    finally { setLoading(false) }
  }
  useEffect(() => { void load() }, [])
  function open(entry: GlossaryEntry) {
    detailId.current = entry.id
    setSelected(entry); setHistory(null); setHistoryError('')
    form.setFieldsValue({ user_note: entry.user_note, aliases: entry.aliases.join('、') })
  }
  async function save() {
    if (!selected) return
    const values = await form.validateFields()
    setSaving(true)
    try {
      const result = await saveGlossary(selected, values.user_note ?? '', (values.aliases ?? '').split(/[、,，\n]/).map(v => v.trim()).filter(Boolean))
      setRows(old => old.map(v => v.id === result.id ? result : v))
      if (detailId.current === result.id) open(result)
      message.success('已保存')
    } catch (err) {
      const conflict = (err as { response?: { status?: number } }).response?.status === 409
      message.error(conflict ? '词条已被更新，请关闭详情并刷新后再保存；当前输入已保留' : '保存失败，当前输入已保留')
    } finally { setSaving(false) }
  }
  const filtered = rows.filter(t => `${t.term} ${t.aliases.join(' ')} ${t.scope} ${t.user_note}`.toLocaleLowerCase().includes(q.trim().toLocaleLowerCase()))
  return <div className="glossary-settings">
    <Typography.Title level={3}>术语管理</Typography.Title>
    <Space className="glossary-toolbar"><Input.Search aria-label="搜索术语" placeholder="搜索术语、别名或适用范围" allowClear value={q} onChange={e => setQ(e.target.value)} />
      <Button onClick={() => void load()} loading={loading}>刷新</Button></Space>
    {error && <Alert type="error" showIcon message={error} />}
    <Table rowKey="id" dataSource={filtered} loading={loading} pagination={{ pageSize: 15, showSizeChanger: false }} columns={[
      { title: '术语', dataIndex: 'term', render: (_, t) => <Button type="link" onClick={() => open(t)}>{t.term}</Button> },
      { title: '说明', render: (_, t) => t.user_note || t.plain_explanation },
      { title: '来源状态', render: (_, t) => <Tag>{t.authority ? t.status : '无权威引用'}</Tag> },
      { title: '适用范围', dataIndex: 'scope' },
    ]} />
    <Drawer title={selected?.term} open={!!selected} onClose={() => { detailId.current = null; setSelected(null) }} width={720} destroyOnClose>
      {selected && <>
        <Tag>{selected.authority ? selected.status : '无权威引用'}</Tag>
        <Descriptions column={1} size="small" items={[
          { key: 'scope', label: '适用范围', children: selected.scope },
          { key: 'revision', label: '版本', children: `修订 ${selected.revision} · 研究资料 ${selected.research_version}` },
        ]} />
        <Typography.Title level={5}>来源原文</Typography.Title>
        <Typography.Paragraph className="glossary-original">{selected.source_definition || '未取得直接定义原文'}</Typography.Paragraph>
        <Typography.Title level={5}>通俗说明（编写）</Typography.Title>
        <Typography.Paragraph>{selected.plain_explanation}</Typography.Paragraph>
        {selected.hsbc_mapping && <Typography.Paragraph>汇丰对照：{selected.hsbc_mapping}</Typography.Paragraph>}
        {selected.gap_or_caution && <Typography.Paragraph type="secondary">{selected.gap_or_caution}</Typography.Paragraph>}
        <List size="small" dataSource={selected.sources} renderItem={s => <List.Item><div>
          {citationUrl(s.url) ? <a href={citationUrl(s.url)} target="_blank" rel="noreferrer">{s.title}</a> : <strong>{s.title}</strong>}
          <div>{s.publisher} · {s.version}</div><div>{s.locator}</div>
          <Typography.Text type="secondary">{s.status}；{s.scope}</Typography.Text>
        </div></List.Item>} />
        <Form form={form} layout="vertical" disabled={!canEdit || saving}>
          <Form.Item name="user_note" label="用户说明"><Input.TextArea rows={4} maxLength={12000} /></Form.Item>
          <Form.Item name="aliases" label="别名（用顿号分隔）"><Input maxLength={3000} /></Form.Item>
          {canEdit && <Button type="primary" loading={saving} onClick={() => void save()}>保存</Button>}
        </Form>
        <Button type="link" onClick={() => {
          const id = selected.id; setHistoryError('')
          void glossaryHistory(id).then(rows => { if (detailId.current === id) setHistory(rows) })
            .catch(() => { if (detailId.current === id) setHistoryError('历史加载失败，请重试') })
        }}>修改历史</Button>
        {historyError && <Alert type="error" message={historyError} />}
        {history && <List dataSource={history} renderItem={h => <List.Item><div>
          <strong>修订 {h.revision} · {h.actor_name}</strong> · {new Date(h.created_at).toLocaleString()}
          <div>{h.after.user_note || '未填写用户说明'}；别名：{h.after.aliases.join('、') || '无'}</div>
          <Typography.Text type="secondary">{h.reason || '未填写理由'}</Typography.Text>
        </div></List.Item>} />}
      </>}
    </Drawer>
  </div>
}
