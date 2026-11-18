import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { DocumentOut } from '@/types'
import { currentDocumentField, goodsFieldSummary } from '@/parsing/goodsFieldSummary'
import ParsingEvidencePanel from '@/views/task-object/ParsingEvidencePanel'

function material(rows: unknown[], status = 'missing'): DocumentOut {
  return { id: 81, doc_code: 'GOODS', type_code: 'INVOICE', pdf_file: 'synthetic.pdf',
    fields: { line_items: rows, _parsing: { fields: {
      unit_price: { machine: { key: 'unit_price', label: '单价', value: null, status, kind: 'number', confidence: 0 } },
      line_items: { machine: { key: 'line_items', label: '货物明细', value: rows, status: 'accepted', kind: 'json', confidence: 0 } },
    } } }, field_sources: {}, field_decisions: { unit_price: { working_value: null, verification_status: status } } }
}

describe('货物概要按当前明细显示，保留标量和人工核实事实', () => {
  it.each([
    [[{ unit_price: '12.30' }, { unit_price: '18.90' }], '多项，见货物明细'],
    [[{ unit_price: '12.30' }], '已识别，见货物明细'],
    [[{ unit_price: '12.30' }, { description: '未读到单价' }], '部分识别（1/2项），见货物明细'],
  ])('空概要用明细提示，编辑框保持实际空值 %j', (rows, text) => {
    const doc = material(rows as unknown[]), save = vi.fn()
    render(<ParsingEvidencePanel documents={[doc]} onLocate={vi.fn()} onSaveField={save} />)
    expect(screen.getByText(text as string)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '单价 展开' }))
    expect((screen.getByRole('textbox', { name: '单价 当前值' }) as HTMLTextAreaElement).value).toBe('')
    expect(save).not.toHaveBeenCalled()
    expect(doc.field_decisions!.unit_price.working_value).toBeNull()
  })

  it('全缺保持未识别，不能把旧机器明细冒充当前有效值', () => {
    const doc = material([{ unit_price: '12.30' }, { unit_price: '18.90' }])
    doc.field_decisions!.line_items = { working_value: [], effective_value: doc.fields.line_items }
    expect(goodsFieldSummary(doc, 'unit_price', null)).toBeNull()
    expect(currentDocumentField(doc, 'line_items')).toEqual([])
    expect(goodsFieldSummary(material([{}, {}]), 'unit_price', null)).toBeNull()
    delete doc.field_decisions!.line_items
    delete doc.fields.line_items
    doc.fields._parsing.fields.line_items.machine.effective_value = null
    expect(goodsFieldSummary(doc, 'unit_price', null)).toBeNull()
  })

  it.each(['absent_in_source', 'masked_in_source'])('人工%s优先，不能由明细覆盖', status => {
    const doc = material([{ unit_price: '12.30' }, { unit_price: '18.90' }], status)
    render(<ParsingEvidencePanel documents={[doc]} onLocate={vi.fn()} />)
    expect(screen.queryByText('多项，见货物明细')).toBeNull()
    expect(screen.getByText(status === 'absent_in_source' ? '原件无此项' : '原件遮挡')).toBeTruthy()
  })

  it('人工单价不被明细替代；数量和单位分别检查，不推导计价单位', () => {
    const doc = material([{ unit_price: '12.30', quantity: '2', unit: '箱' }, { unit_price: '18.90', quantity: '3', unit: '件' }])
    expect(goodsFieldSummary(doc, 'unit_price', '17.00')).toBeNull()
    expect(goodsFieldSummary(doc, 'quantity', null)?.text).toBe('多项，见货物明细')
    expect(goodsFieldSummary(doc, 'quantity_unit', null)?.text).toBe('多项，见货物明细')
    expect(goodsFieldSummary(doc, 'price_unit', null)).toBeNull()
  })
})
