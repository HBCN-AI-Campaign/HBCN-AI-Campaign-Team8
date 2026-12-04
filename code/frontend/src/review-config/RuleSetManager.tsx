import { useEffect, useRef, useState } from 'react'
import { Alert, App, Button, Form, Input, Modal, Select, Space } from 'antd'
import { apiErrorMessage } from '@/api'
import { reviewConfigApi } from './api'
import type { RuleSet } from './types'

export default function RuleSetManager({ selected, onSelect, onUpdated, canEdit }: {
  selected?: string; onSelect: (id?: string) => void; onUpdated: () => void; canEdit: boolean
}) {
  const { message } = App.useApp()
  const [sets, setSets] = useState<RuleSet[]>([])
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [dialog, setDialog] = useState<'set' | 'rule' | null>(null)
  const [form] = Form.useForm()
  const activeSet = Form.useWatch('rule_set_id', form) as string | undefined
  const fieldOptions = sets.find(item => item.id === activeSet)?.definition.document_types?.flatMap(type =>
    (type.fields ?? []).map(field => ({ value: `${type.code}:${field.key}`, label: `${type.label} / ${field.label}` }))) ?? []
  const generation = useRef(0)
  const load = async () => {
    const request = ++generation.current
    try {
      const data = await reviewConfigApi.ruleSets()
      if (request === generation.current) { setSets(data.items); setError('') }
    } catch (error) { if (request === generation.current) setError(apiErrorMessage(error, '规则集读取失败')) }
  }
  useEffect(() => { void load(); return () => { generation.current += 1 } }, [])
  const open = (type: 'set' | 'rule') => {
    form.resetFields(); form.setFieldsValue({ rule_set_id: selected, business_stage: 'pre_loan', importance: 'medium' }); setDialog(type)
  }
  const submit = async () => {
    let values
    try { values = await form.validateFields() } catch { return }
    setBusy(true); setError('')
    try {
      if (dialog === 'set') {
        const item = await reviewConfigApi.createSet({ id: values.id, name: values.name, business_stage: values.business_stage })
        onSelect(item.id)
      } else {
        await reviewConfigApi.createRule({ rule_id: values.rule_id, rule_set_id: values.rule_set_id,
          title: values.title, description: values.description, ai_prompt: values.ai_prompt,
          importance: values.importance, dependencies: (values.dependencies ?? []).map((value: string) => {
            const [document_type, field_key] = value.split(':'); return { document_type, field_key }
          }), enabled: true })
      }
      setDialog(null); await load()
      if (dialog !== 'set') onUpdated()
      message.success('已保存；新审核将使用对应配置，历史结果保留。')
    } catch (error) { setError(apiErrorMessage(error, '保存未完成')) }
    finally { setBusy(false) }
  }
  const importRules = async () => {
    setBusy(true); setError('')
    try {
      const result = await reviewConfigApi.importTeam9()
      await load(); onUpdated(); message.success(`已导入担保规则，共 ${result.imported_rule_count} 条。`)
    } catch (error) { setError(apiErrorMessage(error, '导入未完成，请核对目录后重试')) }
    finally { setBusy(false) }
  }
  return <>
    <Space wrap style={{ marginBottom: 12 }}>
      <Select aria-label="规则所属规则集" value={selected} placeholder="全部规则集" allowClear style={{ minWidth: 220 }}
        options={sets.map(item => ({ value: item.id, label: item.name }))} onChange={onSelect} disabled={busy} />
      {canEdit && <><Button disabled={busy} onClick={() => open('set')}>新增规则集</Button>
        <Button disabled={busy || !sets.length} onClick={() => open('rule')}>新增规则</Button>
        <Button loading={busy && !dialog} disabled={busy} onClick={() => void importRules()}>导入第9组规则</Button></>}
    </Space>
    {error && !dialog && <Alert type="error" showIcon message={error} action={<Button onClick={() => void load()}>重试读取</Button>} />}
    {dialog && <Modal open title={dialog === 'set' ? '新增规则集' : '新增规则'} onCancel={() => !busy && setDialog(null)}
      confirmLoading={busy} onOk={() => void submit()} okText="保存" cancelText="取消" destroyOnClose>
      {error && <Alert type="error" showIcon message={error} />}
      <Form form={form} layout="vertical">
        {dialog === 'set' ? <>
          <Form.Item name="name" label="规则集名称" rules={[{ required: true, whitespace: true }]}><Input /></Form.Item>
          <Form.Item name="id" label="规则集标识" rules={[{ required: true }, { pattern: /^[a-z][a-z0-9_]*$/, message: '使用小写字母、数字与下划线，以字母开头' }]}><Input /></Form.Item>
          <Form.Item name="business_stage" label="业务阶段" rules={[{ required: true }]}><Select options={[
            { value: 'pre_loan', label: '贷前文件审核' }, { value: 'disbursement', label: '放款文件审核' }, { value: 'post_loan', label: '贷后文件审核' },
          ]} /></Form.Item>
        </> : <>
          <Form.Item name="rule_set_id" label="所属规则集" rules={[{ required: true }]}><Select options={sets.map(item => ({ value: item.id, label: item.name }))} /></Form.Item>
          <Form.Item name="rule_id" label="规则编号" rules={[{ required: true, whitespace: true }]}><Input maxLength={64} /></Form.Item>
          <Form.Item name="title" label="规则名称" rules={[{ required: true, whitespace: true }]}><Input /></Form.Item>
          <Form.Item name="description" label="检查说明" rules={[{ required: true, whitespace: true }]}><Input.TextArea rows={3} /></Form.Item>
          <Form.Item name="ai_prompt" label="AI审核要求" rules={[{ required: true, whitespace: true }]}><Input.TextArea rows={5} /></Form.Item>
          <Form.Item name="dependencies" label="相关材料字段（可选）"><Select mode="multiple" options={fieldOptions} /></Form.Item>
          <Form.Item name="importance" label="重要性"><Select options={[{ value: 'high', label: '高' }, { value: 'medium', label: '中' }, { value: 'low', label: '低' }]} /></Form.Item>
        </>}
      </Form>
    </Modal>}
  </>
}
