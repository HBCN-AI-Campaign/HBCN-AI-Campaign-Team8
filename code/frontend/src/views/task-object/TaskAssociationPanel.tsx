import { useEffect, useState } from 'react'
import { Alert, Button, Select, Space, Switch, Tag, Typography } from 'antd'
import type { TaskAssociationOut, TaskAssociationUpdate } from '@/types'
import { typeLabel } from '@/utils'

type Props = {
  association: TaskAssociationOut
  canEdit: boolean
  loading?: boolean
  onSave: (payload: TaskAssociationUpdate) => Promise<void> | void
  onModeChange?: (required: boolean) => Promise<void>
}

export default function TaskAssociationPanel({ association, canEdit, loading = false, onSave, onModeChange }: Props) {
  const [selected, setSelected] = useState<Record<number, number[]>>({})
  const [saving, setSaving] = useState(false)
  const [changingMode, setChangingMode] = useState(false)

  useEffect(() => {
    setSelected(Object.fromEntries(association.groups.map(group => [group.payment_doc_id, group.material_doc_ids])))
  }, [association])

  const materialById = new Map(association.materials.map(material => [material.doc_id, material]))
  const materialOptions = association.materials.map(material => ({
    value: material.doc_id,
    label: `${typeLabel(material.type_code)} · ${material.label || material.doc_code}`,
    searchText: `${typeLabel(material.type_code)} ${material.search_text || material.label || material.doc_code}`,
  }))
  const normalizeSearch = (value: string) => value.toLocaleLowerCase().replace(/[\s,，]/g, '')
  const dirty = association.groups.some(group => {
    const current = [...(selected[group.payment_doc_id] ?? [])].sort((a, b) => a - b)
    const initial = [...group.material_doc_ids].sort((a, b) => a - b)
    return current.length !== initial.length || current.some((id, index) => id !== initial[index])
  })
  const showConfirm = association.required && !association.confirmed

  async function save(confirm: boolean) {
    setSaving(true)
    try {
      await onSave({
        groups: association.groups.map(group => ({
          payment_doc_id: group.payment_doc_id,
          material_doc_ids: selected[group.payment_doc_id] ?? [],
        })),
        confirm,
      })
    } finally {
      setSaving(false)
    }
  }

  return (
    <section aria-label="材料关联">
      <Space style={{ marginBottom: 12 }}>
        <Switch aria-label="审核前确认材料关联" checked={association.required}
          disabled={!canEdit || loading || saving || !onModeChange} loading={changingMode}
          onChange={async required => {
            setChangingMode(true)
            try { await onModeChange?.(required) } finally { setChangingMode(false) }
          }} />
        <span>审核前确认材料关联</span>
      </Space>
      <Typography.Paragraph type="secondary">开启后，识别与关联完成时等待确认；关闭后直接进入审核。</Typography.Paragraph>
      <Space align="center" style={{ marginBottom: 12 }}>
        <Typography.Title level={5} style={{ margin: 0 }}>材料关联</Typography.Title>
        <Tag color={association.confirmed ? 'green' : association.status === 'failed' ? 'red' : 'blue'}>
          {association.confirmed ? '已确认' : association.status === 'reviewing' ? '复审中' : association.status === 'failed' ? '处理失败'
            : association.status === 'queued' ? '正在识别关联' : association.required ? '待确认' : '当前工作关联'}
        </Tag>
      </Space>

      {association.required && !association.confirmed && (
        <Alert
          type="info"
          showIcon
          message="核对支付指令与其支持材料的归属，确认后继续审核。"
          style={{ marginBottom: 12 }}
        />
      )}

      {association.groups.length === 0 ? (
        <Alert type="info" showIcon message="当前没有可关联的支付指令分组。" />
      ) : (
        <Space direction="vertical" size={12} style={{ display: 'flex' }}>
          {association.groups.map(group => (
            <div key={group.payment_doc_id}>
              <Typography.Text strong>{group.payment_doc_code}</Typography.Text>
              <Select
                aria-label={`为${group.payment_doc_code}选择支持材料`}
                mode="multiple"
                showSearch
                filterOption={(input, option) => normalizeSearch(option?.searchText || '')
                  .includes(normalizeSearch(input))}
                style={{ width: '100%', marginTop: 6 }}
                placeholder="搜索编号、供应商/收款人或金额，选择支持材料"
                value={selected[group.payment_doc_id] ?? []}
                disabled={!canEdit || loading || saving}
                options={materialOptions}
                optionRender={option => <span style={{ whiteSpace: 'normal', overflowWrap: 'anywhere' }}>{option.label}</span>}
                onChange={ids => setSelected(previous => ({ ...previous, [group.payment_doc_id]: ids }))}
              />
              {group.reason && <Typography.Paragraph type="secondary" style={{ marginTop: 6 }}>{group.reason}</Typography.Paragraph>}
              {dirty && <Typography.Paragraph type="secondary" style={{ marginTop: 6 }}>
                保存前：{group.material_doc_ids.map(id => materialById.get(id)?.doc_code).join('、') || '未关联'}
                {' → '}{(selected[group.payment_doc_id] ?? []).map(id => materialById.get(id)?.doc_code).join('、') || '未关联'}
              </Typography.Paragraph>}
            </div>
          ))}
        </Space>
      )}

      {association.unassigned_document_ids.length > 0 && (
        <Typography.Paragraph type="secondary" style={{ margin: '12px 0 0' }}>
          未关联材料：{association.unassigned_document_ids
            .map(id => materialById.get(id)?.doc_code ?? `单据 ${id}`).join('、')}
        </Typography.Paragraph>
      )}

      {canEdit && association.groups.length > 0 && (
        <Space style={{ marginTop: 14 }}>
          <Button
            type="primary"
            loading={saving || loading}
            disabled={changingMode || (!dirty && !showConfirm)}
            onClick={() => save(showConfirm)}
          >
            {showConfirm ? '确认关联并继续审核' : '保存关联并重新审核'}
          </Button>
        </Space>
      )}
    </section>
  )
}
