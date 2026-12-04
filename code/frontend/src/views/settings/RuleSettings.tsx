import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Alert, App, Button, Collapse, Drawer, Form, Input, Popconfirm, Select, Space, Spin, Switch, Table, Tag, Typography,
} from 'antd'
import { apiErrorMessage } from '@/api'
import {
  ruleSettingsApi, type RuleDataDependency, type RuleField, type RuleImportance, type RuleRevision,
  type SharedDataDocument,
} from './ruleSettingsApi'
import './RuleSettings.css'
import RuleSetManager from '@/review-config/RuleSetManager'

const importanceText: Record<RuleImportance, string> = { high: '高', medium: '中', low: '低' }
const fieldValue = (field: { document_type: string; field_key: string }) =>
  `${field.document_type}:${field.field_key}`
interface EditorValues {
  description: string
  ai_prompt: string
  dependencies: string[]
  data_dependencies: RuleDataDependency[]
  importance: RuleImportance
  enabled: boolean
  reason: string
}
const editorValues = (row: RuleRevision): EditorValues => ({
  description: row.description, ai_prompt: row.ai_prompt,
  dependencies: row.dependencies.map(fieldValue), importance: row.importance,
  data_dependencies: row.data_dependencies || [],
  enabled: row.enabled, reason: '',
})
const timeText = (value: string | null) => value
  ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '时间未记录'

/** Main UI owns route/navigation and marks the review seam connected after QA. */
export default function RuleSettings({ reviewBindingConnected = false }: { reviewBindingConnected?: boolean } = {}) {
  const { message } = App.useApp()
  const [form] = Form.useForm<EditorValues>()
  const [rows, setRows] = useState<RuleRevision[]>([])
  const [ruleSetId, setRuleSetId] = useState<string>()
  const [fields, setFields] = useState<RuleField[]>([])
  const [sharedDocuments, setSharedDocuments] = useState<SharedDataDocument[]>([])
  const [sharedDocumentsError, setSharedDocumentsError] = useState('')
  const [canEdit, setCanEdit] = useState(false)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [search, setSearch] = useState('')
  const [importance, setImportance] = useState<RuleImportance | undefined>()
  const [enabledFilter, setEnabledFilter] = useState<'enabled' | 'disabled' | undefined>()
  const [open, setOpen] = useState(false)
  const [editorLoading, setEditorLoading] = useState(false)
  const [editorError, setEditorError] = useState('')
  const [selected, setSelected] = useState<RuleRevision | null>(null)
  const [versions, setVersions] = useState<RuleRevision[]>([])
  const [saving, setSaving] = useState(false)
  const [savedNotice, setSavedNotice] = useState('')
  const listRequest = useRef(0)
  const editorRequest = useRef(0)
  const activeId = useRef('')

  const load = async () => {
    const request = ++listRequest.current
    setLoading(true)
    setLoadError('')
    try {
      const [catalog, vocabulary] = await Promise.all([ruleSettingsApi.list(ruleSetId), ruleSettingsApi.fields(ruleSetId)])
      if (request !== listRequest.current) return
      setRows(catalog.items)
      setCanEdit(catalog.can_edit)
      setFields(vocabulary)
      try {
        setSharedDocuments(await ruleSettingsApi.sharedDocuments())
        setSharedDocumentsError('')
      } catch (error) {
        setSharedDocuments([])
        setSharedDocumentsError(apiErrorMessage(error, '数据目录读取失败'))
      }
    } catch (error) {
      if (request !== listRequest.current) return
      setLoadError(apiErrorMessage(error, '规则目录读取失败'))
    } finally { if (request === listRequest.current) setLoading(false) }
  }
  useEffect(() => {
    void load()
    return () => { ++listRequest.current; ++editorRequest.current }
  }, [ruleSetId])

  const openRule = async (id: string) => {
    const request = ++editorRequest.current
    activeId.current = id
    setOpen(true)
    setEditorLoading(true)
    setEditorError('')
    setSelected(null)
    setVersions([])
    form.resetFields()
    try {
      const [current, history] = await Promise.all([ruleSettingsApi.get(id), ruleSettingsApi.history(id)])
      if (request !== editorRequest.current) return
      setSelected(current)
      setVersions(history)
      form.setFieldsValue(editorValues(current))
    } catch (error) {
      if (request === editorRequest.current) setEditorError(apiErrorMessage(error, '规则读取失败'))
    } finally { if (request === editorRequest.current) setEditorLoading(false) }
  }
  const close = () => {
    if (saving) return
    ++editorRequest.current
    activeId.current = ''
    setOpen(false)
  }
  const historical = !!selected && versions.length > 0 && selected.version !== versions[0].version
  const editable = canEdit && !historical && !editorLoading && !saving
  const save = async (values: EditorValues) => {
    if (!selected || !editable) return
    const request = editorRequest.current
    setSaving(true)
    setEditorError('')
    try {
      const row = await ruleSettingsApi.save(selected.rule_id, {
        expected_version: selected.version,
        description: values.description, ai_prompt: values.ai_prompt,
        dependencies: values.dependencies.map(value => {
          const [document_type, field_key] = value.split(':')
          return { document_type, field_key }
        }),
        data_dependencies: values.data_dependencies || [],
        importance: values.importance, enabled: values.enabled, reason: values.reason,
      })
      if (request !== editorRequest.current) return
      ++listRequest.current
      setLoading(false)
      setRows(previous => previous.map(item => item.rule_id === row.rule_id ? row : item))
      setSelected(row)
      setVersions(previous => [row, ...previous])
      form.setFieldsValue(editorValues(row))
      const notice = `${row.rule_id} 已保存 v${row.version}（${row.enabled ? '已启用' : '已停用'}）；旧结果待应用规则变更。`
      setSavedNotice(notice)
      message.success(notice)
    } catch (error) {
      if (request === editorRequest.current) setEditorError(apiErrorMessage(error, '保存尚未确认，请重新读取版本后核对'))
    } finally { if (request === editorRequest.current) setSaving(false) }
  }
  const toggleRule = async (current: RuleRevision) => {
    if (!canEdit || saving) return
    setSaving(true)
    try {
      const row = await ruleSettingsApi.save(current.rule_id, {
        expected_version: current.version,
        description: current.description, ai_prompt: current.ai_prompt,
        dependencies: current.dependencies, data_dependencies: current.data_dependencies || [],
        importance: current.importance, enabled: !current.enabled,
        reason: current.enabled ? '停用这项检查' : '启用这项检查',
      })
      ++listRequest.current
      setLoading(false)
      setRows(previous => previous.map(item => item.rule_id === row.rule_id ? row : item))
      setSavedNotice(`${row.rule_id} 已保存 v${row.version}（${row.enabled ? '已启用' : '已停用'}）；旧结果待应用规则变更。`)
    } catch (error) {
      message.error(apiErrorMessage(error, '保存尚未确认，请刷新目录后核对'))
    } finally { setSaving(false) }
  }
  const deleteRule = async (row: RuleRevision) => {
    setSaving(true)
    try {
      await ruleSettingsApi.delete(row.rule_id, row.version)
      ++listRequest.current
      setRows(previous => previous.filter(item => item.rule_id !== row.rule_id))
      setSavedNotice(`${row.rule_id} 已删除；后续审核不再检查本项，历史结果和版本保留。`)
    } catch (error) { message.error(apiErrorMessage(error, '删除尚未确认，请刷新目录核对')) }
    finally { setSaving(false) }
  }
  const visibleRows = useMemo(() => rows.filter(row =>
    (!importance || row.importance === importance)
    && (!enabledFilter || row.enabled === (enabledFilter === 'enabled'))
    && (!search.trim() || `${row.rule_id} ${row.title} ${row.category} ${row.description}`
      .toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))), [rows, importance, enabledFilter, search])
  const fieldOptions = fields.map(field => ({
    value: fieldValue(field), label: `${field.document_label} / ${field.field_label} (${field.field_key})`,
  }))

  return <section className="rule-settings" aria-label="规则维护">
    <RuleSetManager selected={ruleSetId} onSelect={setRuleSetId} onUpdated={() => void load()} canEdit={canEdit} />
    <div className="rule-settings-heading">
      <div><Typography.Title level={4}>规则维护</Typography.Title>
        <Typography.Text type="secondary">保存只更新配置。返回案件选择“重审受影响项”应用全部受影响实例；单项重审只更新所选项，历史记录保留。</Typography.Text></div>
      <Button onClick={() => void load()} loading={loading} disabled={saving}>刷新目录</Button>
    </div>
    {!reviewBindingConnected && <Alert type="warning" showIcon
      message="规则维护模块已就绪，审核版本接线待统一联调"
      description="保存会持久化规则新版本；当前页面不触发审核。执行链接入后，显式新审核才使用所捕获的版本。" />}
    {loadError && <Alert type="error" showIcon message={loadError} action={<Button onClick={() => void load()}>重试读取</Button>} />}
    {savedNotice && <Alert type="info" showIcon message={savedNotice}
      description="保存未执行审核。案件中的旧版本结果需显式应用；停用后，该项不进行规则计算或 AI 检查，未执行不代表通过。" />}
    <Space wrap className="rule-settings-filters">
      <Input aria-label="搜索规则" placeholder="规则编号、名称或说明" value={search} onChange={event => setSearch(event.target.value)} allowClear />
      <Select aria-label="按重要性筛选" placeholder="全部重要性" value={importance} onChange={setImportance} allowClear
        options={Object.entries(importanceText).map(([value, label]) => ({ value, label }))} />
      <Select aria-label="按启用状态筛选" placeholder="全部状态" value={enabledFilter} onChange={setEnabledFilter} allowClear
        options={[{ value: 'enabled', label: '已启用' }, { value: 'disabled', label: '已停用' }]} />
      <Typography.Text type="secondary">{rows.length} 条规则 · {new Set(rows.map(row => row.rule_no)).size} 组</Typography.Text>
    </Space>
    <Table<RuleRevision> rowKey="rule_id" size="small" loading={loading}
      dataSource={visibleRows} pagination={{ pageSize: 15, showSizeChanger: false }} scroll={{ x: 760 }}
      columns={[
        { title: '编号', dataIndex: 'rule_id', width: 100 },
        { title: '规则', key: 'title', render: (_, row) => <><strong>{row.title}</strong>
          <Typography.Paragraph className="rule-settings-summary" ellipsis={{ rows: 1 }}>{row.description}</Typography.Paragraph></> },
        { title: '重要性', dataIndex: 'importance', width: 90, render: (grade: RuleImportance) =>
          <span className={`rule-importance rule-importance-${grade}`}>{importanceText[grade]}</span> },
        { title: '检查状态', dataIndex: 'enabled', width: 90, render: (value: boolean) => value ? '已启用' : '已停用' },
        { title: '版本', dataIndex: 'version', width: 70, render: (value: number) => `v${value}` },
        { title: '操作', key: 'action', width: 210, render: (_, row) => <Space>
          <Button type="link" onClick={() => void openRule(row.rule_id)} disabled={saving}>{canEdit ? '编辑' : '查看'}</Button>
          {canEdit && <Button type="link" disabled={saving} onClick={() => void toggleRule(row)}>
            {row.enabled ? '停用这项检查' : '启用这项检查'}</Button>}
          {canEdit && <Popconfirm title="删除这条规则？" description="后续审核不再检查本项；已有结果和版本保留，当前案件需显式重审。"
            okText="删除" cancelText="取消" onConfirm={() => deleteRule(row)}>
            <Button type="link" danger disabled={saving}>删除</Button>
          </Popconfirm>}
        </Space> },
      ]} />
    <Drawer rootClassName="rule-settings-drawer" open={open} title={`规则 ${activeId.current}`} width={720} onClose={close}
      closable={!saving} maskClosable={!saving} keyboard={!saving}
      footer={<Space><Button onClick={close} disabled={saving}>关闭</Button>
        {canEdit && !historical && <Button type="primary" onClick={() => form.submit()} loading={saving}
          disabled={!selected || editorLoading}>保存为新版本</Button>}
        {historical && <Button onClick={() => void openRule(activeId.current)}>读取当前版本</Button>}</Space>}>
      <Spin spinning={editorLoading}>
        {editorError && <Alert type="error" showIcon message={editorError}
          action={<Button disabled={saving} onClick={() => void openRule(activeId.current)}>重新读取版本</Button>} />}
        {selected && <>
          <div className="rule-settings-version">
            <strong>{selected.title}</strong>
            <Select aria-label="查看版本历史" value={selected.version} disabled={saving}
              options={versions.map(row => ({ value: row.version,
                label: `v${row.version} · ${row.audit.actor_name} · ${timeText(row.audit.created_at)}` }))}
              onChange={value => {
                const row = versions.find(item => item.version === value)
                if (row) { setSelected(row); form.setFieldsValue(editorValues(row)); setEditorError('') }
              }} />
            <Typography.Text type="secondary">
              {selected.audit.actor_name} · {timeText(selected.audit.created_at)} · {selected.audit.reason || '未填写理由'}
            </Typography.Text>
          </div>
          {historical && <Alert type="info" message="正在查看不可变的历史版本，仅可读取。" />}
          {!canEdit && <Alert type="info" message="当前账号可查看规则；维护操作需要经办人或复核人角色。" />}
          <Form<EditorValues> form={form} layout="vertical" disabled={!editable} onFinish={save}>
            <div className="rule-settings-options">
              <Form.Item name="importance" label="重要性（规则基准）" rules={[{ required: true }]}>
                <Select options={Object.entries(importanceText).map(([value, label]) => ({ value, label }))} />
              </Form.Item>
              <Form.Item name="enabled" label="启用这项检查" valuePropName="checked"><Switch checkedChildren="启用" unCheckedChildren="停用" /></Form.Item>
            </div>
            <Typography.Paragraph type="secondary" className="rule-settings-note">
              重要性不代表本案通过或不通过。停用后，后续执行跳过本项规则计算与 AI 检查，显示已停用、未执行；历史原判和引用保留。保存不会自动重审。
            </Typography.Paragraph>
            <Form.Item name="dependencies" label="关联字段">
              <Select mode="multiple" optionFilterProp="label" options={fieldOptions} placeholder="从既有字段目录中选择"
                tagRender={({ label, onClose, closable }) => <Tag className="rule-settings-field">
                  {label}{closable && editable && <button type="button" aria-label={`移除字段 ${label}`}
                    onMouseDown={event => { event.preventDefault(); event.stopPropagation() }} onClick={onClose}>×</button>}
                </Tag>} />
            </Form.Item>
            <Typography.Title level={5}>数据依赖</Typography.Title>
            <Typography.Paragraph type="secondary" className="rule-settings-note">
              搜索文件名或粘贴编号后选择，库区和版本逐项保存。需要多份数据时点击“添加数据依赖”，已有项会保留；每项可单独移除。数据不可用时，审核会提示缺少依据。
            </Typography.Paragraph>
            {sharedDocumentsError && <Alert type="warning" showIcon message="数据目录暂不可用"
              description={sharedDocumentsError} />}
            <Form.List name="data_dependencies">
              {(items, { add, remove }) => <Space direction="vertical" className="rule-settings-data-dependencies" size="middle">
                <Typography.Text type="secondary">已添加 {items.length} 项数据依赖</Typography.Text>
                {items.map(item => {
                  const current = form.getFieldValue(['data_dependencies', item.name, 'document_id'])
                  const library = form.getFieldValue(['data_dependencies', item.name, 'library']) || 'shared'
                  const historical = (selected?.data_dependencies || []).find(dep => dep.document_id === current && (dep.library || 'shared') === library)
                  const options = sharedDocuments.filter(document => document.status === 'published' && document.retrievable !== false && !['failed','withdrawn','quarantined'].includes(document.state || '')).map(document => ({
                    value: `${document.library || 'shared'}:${document.document_id}`,
                    label: `${document.library === 'personal' ? '个人' : '公共'} · ${document.title}`,
                    searchText: `${document.title} ${document.document_id}`,
                  }))
                  if (historical && !options.some(document => document.value === `${library}:${historical.document_id}`)) {
                    options.unshift({ value: `${library}:${historical.document_id}`,
                      label: '已绑定数据（目录中暂不可用）', searchText: historical.document_id })
                  }
                  return <div className="rule-settings-data-dependency" key={item.key}>
                    <Form.Item name={[item.name, 'document_id']} label="数据（本人个人库与公共库）"
                      getValueProps={value => ({ value: value ? `${form.getFieldValue(['data_dependencies', item.name, 'library']) || 'shared'}:${value}` : undefined })}
                      getValueFromEvent={(value: string) => {
                        const [library, id] = value.split(':')
                        form.setFieldValue(['data_dependencies', item.name, 'library'], library)
                        form.setFieldValue(['data_dependencies', item.name, 'owner_id'], undefined)
                        return id
                      }}
                      rules={[{ required: true, message: '请选择可用数据' }]}>
                      <Select showSearch options={options}
                        optionRender={option => <div><div>{option.label}</div><small>{option.value}</small></div>}
                        filterOption={(input, option) => (option?.searchText || '').toLocaleLowerCase().includes(input.trim().toLocaleLowerCase())}
                        placeholder="搜索文件名或粘贴编号后选择" onChange={value => {
                          const [library, id] = value.split(':')
                          const document = sharedDocuments.find(row => row.document_id === id && (row.library || 'shared') === library)
                          if (document) form.setFieldValue(['data_dependencies', item.name, 'content_sha256'], document.content_sha256)
                          form.setFieldValue(['data_dependencies', item.name, 'purpose'], undefined)
                          form.setFieldValue(['data_dependencies', item.name, 'applicability'], undefined)
                        }} />
                    </Form.Item>
                    <Form.Item name={[item.name, 'library']} hidden><Input readOnly /></Form.Item>
                    <Form.Item name={[item.name, 'owner_id']} hidden><Input readOnly /></Form.Item>
                    <Form.Item name={[item.name, 'content_sha256']} hidden>
                      <Input readOnly />
                    </Form.Item>
                    <Form.Item name={[item.name, 'purpose']} hidden><Input readOnly /></Form.Item>
                    <Form.Item name={[item.name, 'applicability']} hidden><Input readOnly /></Form.Item>
                    <Form.Item noStyle shouldUpdate>{() => {
                      const version = form.getFieldValue(['data_dependencies', item.name, 'content_sha256']) as string | undefined
                      const documentId = form.getFieldValue(['data_dependencies', item.name, 'document_id']) as string | undefined
                      return <>{documentId && <Typography.Paragraph>数据编号：<Typography.Text copyable={{ text: documentId }}>{documentId}</Typography.Text></Typography.Paragraph>}{version && <Typography.Paragraph type="secondary">
                        已绑定版本：{version.slice(0, 12)} · 用途沿用本条规则要求<br/><Typography.Text copyable={{ text: version }}>{version}</Typography.Text>
                      </Typography.Paragraph>}</>
                    }}</Form.Item>
                    <Button type="link" danger onClick={() => remove(item.name)}>移除这项数据依赖</Button>
                  </div>
                })}
                {items.length < 20 && <Button type="dashed" onClick={() => add({
                  document_id: '', content_sha256: '',
                })}>添加数据依赖</Button>}
              </Space>}
            </Form.List>
            <Typography.Paragraph type="secondary" className="rule-settings-note">{selected.dependency_note}</Typography.Paragraph>
            {!!selected.unresolved_references?.length && <Typography.Paragraph type="warning">
              原代码中有未登记字段引用：{selected.unresolved_references.map(fieldValue).join('、')}；保留为来源缺口。
            </Typography.Paragraph>}
            <Collapse className="rule-settings-description" items={[{
              key: 'prompt', label: '规则说明与 AI 检查提示', forceRender: true,
              children: <>
                <Form.Item name="description" label="规则说明" rules={[{ required: true, whitespace: true, max: 16000 }]}>
                  <Input.TextArea autoSize={{ minRows: 3, maxRows: 9 }} />
                </Form.Item>
                <Form.Item name="ai_prompt" label="AI 检查提示" rules={[{ required: true, whitespace: true, max: 16000 }]}>
                  <Input.TextArea autoSize={{ minRows: 4, maxRows: 14 }} />
                </Form.Item>
              </>,
            }]} />
            <Form.Item name="reason" label="修改理由（可空，仍自动留痕）" rules={[{ max: 2000 }]}><Input.TextArea rows={2} /></Form.Item>
          </Form>
          <Collapse items={[{ key: 'source', label: '现有代码与来源（只读）', children: <>
            <p>{selected.deterministic_notice}</p>
            {selected.implementation && <><p>{selected.implementation.file} · {selected.implementation.class_name}</p>
              <small>代码 SHA256：{selected.implementation.sha256}</small>
              <pre>{selected.implementation.code}</pre></>}
            <details><summary>原规则来源与映射</summary><pre>{JSON.stringify(selected.source_mapping, null, 2)}</pre></details>
          </> }]} />
          <Typography.Paragraph type="secondary" className="rule-settings-hash">版本内容 SHA256：{selected.content_hash}</Typography.Paragraph>
        </>}
      </Spin>
    </Drawer>
  </section>
}
