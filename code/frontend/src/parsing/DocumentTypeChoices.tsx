import { Input, Select, Space, Table, Typography } from 'antd'
import { memo } from 'react'
import type { DocumentTypeSelection } from '@/types'
import { TYPE_LABEL } from '@/utils'

export type TypeSelections = Map<File, DocumentTypeSelection>
export const typeSelectionsValid = (choices: TypeSelections) => [...choices.values()].every(
  choice => !choice.type_code || choice.reason.trim().length >= 2)
export const typeSelectionPayload = (files: File[], choices: TypeSelections) =>
  files.map(file => choices.get(file) ?? { type_code: null, reason: '' })

export const DocumentTypeChoices = memo(function DocumentTypeChoices({ files, choices, onChange, disabled, types }: {
  files: File[]; choices: TypeSelections; onChange: (choices: TypeSelections) => void; disabled?: boolean
  types?: Array<{ code: string; label: string }>
}) {
  const update = (file: File, choice: DocumentTypeSelection) => {
    const next = new Map(choices)
    if (choice.type_code) next.set(file, choice)
    else next.delete(file)
    onChange(next)
  }
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Table size="small" pagination={false} rowKey="index" dataSource={files.map((file, index) => ({ file, index }))}
      columns={[
        { title: '文件名', render: (_, row) => `${row.index + 1}. ${row.file.name}` },
        { title: '文件类别', render: (_, { file, index }) => {
          const choice = choices.get(file)
          const label = `第${index + 1}份文件类别`
          return <Space direction="vertical" style={{ width: '100%' }}>
            <Select aria-label={label} disabled={disabled} style={{ minWidth: 240 }} value={choice?.type_code ?? ''}
              options={[{ value: '', label: '自动识别文件类别' }, ...(types ? types.map(item => ({ value: item.code, label: item.label })) : Object.entries(TYPE_LABEL).map(([value, text]) => ({ value, label: text })))]}
              onChange={value => update(file, { type_code: value || null, reason: '' })} />
            {choice?.type_code && <Input aria-label={`第${index + 1}份文件类别依据`} disabled={disabled} maxLength={500}
              placeholder="填写原件标题或其他分类依据" value={choice.reason}
              status={choice.reason.trim().length < 2 ? 'warning' : undefined}
              onChange={event => update(file, { ...choice, reason: event.target.value })} />}
          </Space>
        } },
        { title: '大小', render: (_, { file }) => `${(file.size / 1024).toFixed(0)} KB` },
      ]} />
    <Typography.Text type="secondary">默认自动识别。名称不明确或类别不符时，可按原件选择类别并填写依据；选择类别不代表审核通过。系统不自动拆分一份文件中的多种单据。</Typography.Text>
  </Space>
})
