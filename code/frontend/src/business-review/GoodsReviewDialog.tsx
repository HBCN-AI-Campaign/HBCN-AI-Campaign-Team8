import { useEffect, useRef, useState } from 'react'
import { Alert, Button, Collapse, Form, Input, InputNumber, Modal, Select, Space, Typography } from 'antd'
import { businessReviewApi as api } from '@/business-review/api'
import { goodsColumns, type GoodsCellSource, type GoodsColumn, type GoodsReadRow, type GoodsReviewContext, type ReviewEvidence } from './types'

const labels: Record<GoodsColumn, string> = { description: '货物说明', quantity: '数量', unit: '数量单位', line_no: '原件行号', unit_price: '单价', amount: '商品金额', currency: '商品币种' }
const required = new Set<GoodsColumn>(['description', 'quantity', 'unit'])
type DraftSource = Pick<GoodsCellSource, 'page' | 'quote'>
type DraftRow = Partial<Record<GoodsColumn, { sources: DraftSource[] }>>
interface Draft { rows: DraftRow[]; expected_rows?: number; all_pages_checked: boolean; references: 'none' | 'included' | 'missing'; reason: string }
const blankRow = (): DraftRow => Object.fromEntries(goodsColumns.map(column => [column, { sources: [{ page: 1, quote: '' }] }]))

export default function GoodsReviewDialog({ code, inputDigest, onClose, onSaved, onSource }: {
  code: string; inputDigest: string; onClose: () => void; onSaved: () => Promise<void>; onSource: (e: ReviewEvidence) => void
}) {
  const [context, setContext] = useState<GoodsReviewContext | null>(null)
  const [selected, setSelected] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [form] = Form.useForm<Draft>()
  const drafts = useRef<Record<string, Draft>>({})
  const generation = useRef(0)
  useEffect(() => {
    const current = ++generation.current
    setContext(null); setSelected(''); setError(''); drafts.current = {}; form.resetFields()
    api.goodsReviewContext(code).then(data => {
      if (generation.current !== current) return
      if (data.input_digest !== inputDigest) { setError('材料版本已变化，请关闭并刷新审核结果后核读。'); return }
      setContext(data)
    }).catch(() => { if (generation.current === current) setError('未能读取当前原件，请关闭后重试。') })
    return () => { generation.current++ }
  }, [code, inputDigest, form])
  const document = context?.documents.find(d => d.doc_code === selected)
  const choose = (value: string) => {
    if (selected) drafts.current[selected] = form.getFieldsValue(true)
    const doc = context?.documents.find(d => d.doc_code === value)
    const prior = doc?.review
    form.resetFields()
    form.setFieldsValue(drafts.current[value] ?? {
      rows: prior?.rows.map(row => Object.fromEntries(goodsColumns.map(column => [column, { sources: row.cells[column]?.map(s => ({ page: s.page, quote: s.quote })) ?? [{ page: 1, quote: '' }] }]))) ?? [blankRow()],
      expected_rows: prior?.expected_rows, all_pages_checked: false, references: 'missing', reason: '',
    })
    setSelected(value); setError('')
  }
  const locate = (page = 1, quote = '', row = 0, column: GoodsColumn = 'description') => {
    if (document) onSource({ ref: `${document.doc_code}.goods-read.${row}.${column}`, doc_code: document.doc_code,
      field: 'line_items', value: quote, file: document.pdf_file, page, bbox: null, quote, confidence: null, verification: 'unknown' })
  }
  const submit = async () => {
    if (!document || !context || context.input_digest !== inputDigest || busy) return
    const draft = await form.validateFields().catch(() => null)
    if (!draft) return
    const rows: GoodsReadRow[] = draft.rows.map(row => {
      const cells = Object.fromEntries(goodsColumns.flatMap(column => {
        const sources = row[column]?.sources ?? []
        return sources.some(s => s.quote?.trim()) ? [[column, sources]] : []
      })) as GoodsReadRow['cells']
      const value = Object.fromEntries(Object.entries(cells).map(([column, sources]) => [column, sources!.map(s => s.quote.trim()).join(' ')])) as GoodsReadRow['value']
      return { value, cells }
    })
    setBusy(true); setError('')
    const current = generation.current
    let saved = false
    try {
      await api.reviewGoods(code, { input_digest: inputDigest, doc_code: selected, file_sha256: document.file_sha256,
        page_count: document.page_count, all_pages_checked: draft.all_pages_checked, references: draft.references,
        expected_rows: draft.expected_rows!, rows, reason: draft.reason })
      saved = true
      if (generation.current === current) await onSaved()
    } catch { if (generation.current === current) setError(saved ? '核读记录已保存，但刷新未完成。请关闭并刷新当前材料后重新审核。' : '核读未保存，请核对原件范围、行数、每格原文及当前材料版本。草稿已保留。') }
    finally { if (generation.current === current) setBusy(false) }
  }
  return <Modal open title="核读整张货物表" width={920} onCancel={onClose} onOk={() => void submit()}
    styles={{ body: { maxHeight: '70vh', overflowY: 'auto' } }}
    okText="保存核读记录" confirmLoading={busy} okButtonProps={{ disabled: !document }}
    cancelButtonProps={{ disabled: busy }} closable={!busy} destroyOnHidden>
    <Alert showIcon type="info" message="逐页核读当前原件及商品附件，逐格填写原文与页码。原件没有的单价、金额、币种或行号请留空；不得从合计反推。保存后须重新审核，不代表本项或整笔通过。" />
    {error && <Alert type="error" showIcon message={error} />}
    <Select aria-label="选择货物原件" placeholder="选择本次核读的原件" value={selected || undefined} disabled={busy || !context}
      style={{ width: '100%', margin: '12px 0' }} onChange={choose}
      options={context?.documents.map(d => ({ value: d.doc_code, label: `${d.doc_code} · ${d.page_count}页${d.verification === 'reviewer' ? ' · 已有人工核读' : ''}` }))} />
    {context && !context.documents.length && <Alert type="warning" message="当前没有可读取的货物原件，请先补件。" />}
    <Form form={form} layout="vertical" disabled={busy}>
    {document && <>
      <Button onClick={() => locate()}>查看整份原件</Button>
        <Form.Item name="all_pages_checked" label="是否已核读全部页面及商品范围" rules={[{ validator: (_, value) => value === true ? Promise.resolve() : Promise.reject(new Error('请先核读全部页面')) }]}>
          <Select options={[{ value: false, label: '尚未核读完毕' }, { value: true, label: '已逐页核读全部商品' }]} />
        </Form.Item>
        <Form.Item name="references" label="商品表及附件范围" rules={[{ validator: (_, value) => value === 'none' || value === 'included' ? Promise.resolve() : Promise.reject(new Error('附件缺失须先补件')) }]}>
          <Select options={[{ value: 'missing', label: '商品附件缺失或范围未确认' }, { value: 'none', label: '原件未引用其他商品附件' }, { value: 'included', label: '商品附件均已包含在本份原件并核读' }]} />
        </Form.Item>
        <Form.Item name="expected_rows" label="原件商品行数（不含合计）" rules={[{ required: true }]}><InputNumber min={1} max={200} precision={0} /></Form.Item>
        <Form.List name="rows" rules={[{ validator: (_, rows) => rows?.length ? Promise.resolve() : Promise.reject(new Error('请登记商品行')) }]}>
          {(rows, { add, remove }, { errors }) => <>
            {rows.map((row, index) => <Collapse key={row.key} defaultActiveKey={['row']} style={{ marginBottom: 12 }} items={[{
              key: 'row', label: `商品第${index + 1}行（本次登记顺序）`, children: <>
                <Typography.Text type="secondary">填写单元格原文，页码可分别指定；货物说明跨页时可添加续页。</Typography.Text>
                {goodsColumns.map(column => <Form.List key={column} name={[row.name, column, 'sources']}>
                  {(sources, operations) => <fieldset style={{ border: '1px solid #eee', margin: '8px 0' }}>
                    <legend>{labels[column]}{required.has(column) ? '（必填）' : '（原件有时填写）'}</legend>
                    {sources.map((source, part) => <Space key={source.key} align="start" style={{ display: 'flex' }}>
                      <Form.Item name={[source.name, 'quote']} label="原件文字" rules={required.has(column) ? [{ required: true, whitespace: true }] : []}>
                        <Input.TextArea aria-label={`${index + 1}行${labels[column]}原文${part + 1}`} rows={1} autoSize={column === 'description' ? { minRows: 2, maxRows: 6 } : false} maxLength={4000} />
                      </Form.Item>
                      <Form.Item name={[source.name, 'page']} label="页码" rules={[{ required: true }]}>
                        <InputNumber aria-label={`${index + 1}行${labels[column]}页码${part + 1}`} min={1} max={document.page_count} precision={0} />
                      </Form.Item>
                      <Button style={{ marginTop: 30 }} onClick={() => {
                        const sourceValue = form.getFieldValue(['rows', row.name, column, 'sources', source.name]) as GoodsCellSource
                        locate(sourceValue?.page, sourceValue?.quote, index, column)
                      }}>查看该格原件</Button>
                      {sources.length > 1 && <Button onClick={() => operations.remove(source.name)}>移除续页</Button>}
                    </Space>)}
                    {column === 'description' && <Button disabled={sources.length >= 8} onClick={() => operations.add({ page: 1, quote: '' })}>添加说明续页</Button>}
                  </fieldset>}
                </Form.List>)}
                <Button danger onClick={() => remove(row.name)}>移除本行</Button>
              </>,
            }]} />)}
            <Button disabled={rows.length >= 200} onClick={() => add(blankRow())}>添加商品行</Button>
            <Form.ErrorList errors={errors} />
          </>}
        </Form.List>
        <Form.Item name="reason" label="核读范围及理由（至少10字）" rules={[{ required: true, whitespace: true, min: 10, max: 4000 }]}><Input.TextArea rows={3} /></Form.Item>
    </>}
    </Form>
  </Modal>
}
