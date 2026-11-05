import { Button, Input, InputNumber, Space, Table, Typography } from 'antd'

export const rowLabels: Record<string, string> = {
  line_no: '原件行号', printed_no: '原件序号',
  description: '货物描述', quantity: '数量', unit: '单位', unit_price: '单价', amount: '金额',
  currency: '币种', tax_basis: '含税口径', name: '名称', borrower: '借款人', borrower_name: '借款人名称',
  facility_amount: '授信额度', facility: '授信品种', purpose: '用途', term: '期限',
  interest: '利率水平', utilization_currency: '可提用币种',
  interest_rate: '利率', payment_threshold: '受托支付门槛', role: '主体角色',
  short_name: '原文简称', name_local: '中文法定名称', facility_name: '授信品种或共享组',
  clause_heading: '条款标题', clause_text: '完整条款原文',
}
export const rowColumns: Record<string, string[]> = {
  line_items: ['description', 'quantity', 'unit', 'unit_price', 'amount', 'currency', 'tax_basis'],
  // 授信段是"品种/额度"，没有借款人这一列（借款人分配在 borrower_allocations）。
  tranches: ['printed_no', 'name', 'facility_amount', 'currency', 'purpose', 'term'],
  borrowers: ['name', 'short_name', 'name_local'],
  facility_limits: ['facility_name', 'amount', 'currency'],
  borrower_allocations: ['facility_name', 'borrower_name', 'amount', 'currency'],
  facility_terms: ['facility_name', 'clause_heading', 'clause_text'],
}
export const numericRowColumns = new Set(['quantity', 'unit_price', 'amount', 'facility_amount', 'payment_threshold'])

export function hasRowEditor(key: string) { return key in rowColumns }

export function FieldRowsEditor({ fieldKey, label, value, onChange, pagination = true, hint = true }: {
  fieldKey: string; label: string; value: Record<string, unknown>[] | null
  onChange: (value: Record<string, unknown>[]) => void
  /** 分页默认开（解析结果页、创建任务页用）。核对面板里关掉：值框自己封顶滚动，
   *  框里再挂一个分页器就成了「框中框」，页脚还会被滚出视野、点不到。 */
  pagination?: boolean
  /** 底部那段提示语。核对面板里不重复（判定说明已经在框下方了）。 */
  hint?: boolean
}) {
  const rows = value ?? []
  const knownColumns = rowColumns[fieldKey] ?? []
  // Unknown keys and structured cells remain in the original row. They are never
  // turned into ordinary text inputs, which would silently change their type.
  const keys = [...new Set([...knownColumns, ...rows.flatMap(row => Object.keys(row))
    .filter(key => key in rowLabels)])]
  const extraDetails = rows.map((row, index) => ({ row: index + 1,
    details: Object.fromEntries(Object.entries(row).filter(([key, cell]) => !keys.includes(key)
      || (cell !== null && typeof cell === 'object'))),
  })).filter(item => Object.keys(item.details).length > 0)
  const update = (index: number, key: string, cell: unknown) =>
    onChange(rows.map((row, i) => i === index ? { ...row, [key]: cell } : row))
  const columns = keys.map(key => ({
    title: rowLabels[key] ?? key, key, width: key === 'clause_text' ? 560 : numericRowColumns.has(key) ? 150 : 180,
    render: (_: unknown, row: Record<string, unknown>) => {
      const index = Number(row.__uiRowKey)
      const cell = row[key]
      const name = `${label}第${index + 1}行${rowLabels[key] ?? key}`
      if (cell !== null && typeof cell === 'object') return <Typography.Text type="secondary">结构化内容，见只读详情</Typography.Text>
      return numericRowColumns.has(key)
        ? <InputNumber<string> stringMode controls={false} aria-label={name} style={{ width: '100%' }}
          value={cell == null ? null : String(cell)} onChange={v => update(index, key, v)} />
        : key === 'clause_text'
          ? <Input.TextArea aria-label={name} autoSize={{ minRows: 4, maxRows: 16 }}
            value={cell == null ? '' : String(cell)} onChange={e => update(index, key, e.target.value)} />
        : <Input aria-label={name} value={cell == null ? '' : String(cell)}
          onChange={e => update(index, key, e.target.value)} />
    },
  }))
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Table size="small" pagination={pagination && rows.length > 10 ? { pageSize: 10, showSizeChanger: false } : false} rowKey="__uiRowKey"
      dataSource={rows.map((row, i) => ({ ...row, __uiRowKey: String(i) }))} columns={[...columns, {
        title: '操作', key: 'actions', width: 90,
        render: (_: unknown, row: Record<string, unknown>) =>
          <Button size="small" onClick={() => onChange(rows.filter((_, i) => i !== Number(row.__uiRowKey)))}>移除此行</Button>,
      }]} scroll={{ x: 'max-content' }} />
    <Button size="small" onClick={() => onChange([...rows, {}])}>增加一行</Button>
    {extraDetails.length > 0 && <details><summary>原始结构与来源（只读）</summary>
      <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify(extraDetails, null, 2)}</pre>
    </details>}
    {hint && <Typography.Text type="secondary">{fieldKey === 'facility_terms'
      ? '请核对每项授信的完整条款，包括跨页续文及限制条件。修改后填写核实说明；条款原文不能替代本次提款适用性核实。'
      : '请逐行核对名称、金额及币种；共享额度不能加总。修改后填写本字段核实说明，原始识别与来源会保留。'}</Typography.Text>}
  </Space>
}
