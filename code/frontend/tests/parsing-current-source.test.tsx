import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ParsingEvidencePanel from '@/views/task-object/ParsingEvidencePanel'
import type { DocumentOut, FieldSource } from '@/types'

const oldSource: FieldSource = { page: 1, bbox: [0.1, 0.1, 0.3, 0.2] }
const newSource: FieldSource = { page: 2, bbox: [0.4, 0.5, 0.7, 0.6] }

function material(value: string | null = '200', edited = true): DocumentOut {
  return {
    id: 51, doc_code: 'SOURCE-ISOLATION', type_code: 'FACILITY_LETTER', pdf_file: 'synthetic.pdf',
    fields: {
      ...(edited ? { _field_edits: [{ field_key: 'amount', old_value: '100', value }] } : {}),
      _parsing: { fields: { amount: { machine: {
        key: 'amount', label: '测试额度', value: '100', kind: 'text', confidence: 0, source: oldSource,
      } } } },
    },
    field_sources: {},
    // The server may retain machine coordinates on the decision after clearing field_sources.
    field_decisions: { amount: { working_value: value, value_origin: edited ? 'human' : 'ai',
      verification_status: 'needs_review', source: oldSource } },
  }
}

function expand() { fireEvent.click(screen.getByRole('button', { name: '测试额度 展开' })) }
function target(source: FieldSource = {}) {
  return { ...source, doc_id: 51, doc_code: 'SOURCE-ISOLATION', type_code: 'FACILITY_LETTER', field_key: 'amount',
    pdf_file: 'synthetic.pdf' }
}

describe('更正后当前值来源与历史机器证据分离', () => {
  it.each(['200', null])('已更正当前值%s没有显式来源时仅浏览原件，计数和筛选一致', value => {
    const locate = vi.fn()
    render(<ParsingEvidencePanel documents={[material(value)]} onLocate={locate} />)
    expand()
    expect(screen.getAllByRole('button', { name: '查看原文' })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: '查看原文' }))
    expect(locate).toHaveBeenCalledExactlyOnceWith(target())
    expect(screen.getByText('1 个字段 · 1 项待核实 · 1 项无法定位')).toBeTruthy()
    fireEvent.click(screen.getByRole('radio', { name: '无法定位（1）' }))
    expect(screen.getByRole('button', { name: '测试额度 收起' })).toBeTruthy()
    expect(screen.getByRole('status').textContent).toBe('显示 1 / 1 个字段')
    expect(screen.getAllByText(value ?? '（空）').length).toBeGreaterThan(0)
  })

  it('已编辑的显式新来源优先于decision保留的旧位置', () => {
    const doc = material(), locate = vi.fn()
    doc.field_sources = { amount: newSource }
    render(<ParsingEvidencePanel documents={[doc]} onLocate={locate} />)
    expand()
    fireEvent.click(screen.getByRole('button', { name: '查看原文' }))
    expect(locate).toHaveBeenCalledExactlyOnceWith(target(newSource))
    expect(screen.getByText('1 个字段 · 1 项待核实 · 0 项无法定位')).toBeTruthy()
    fireEvent.click(screen.getByRole('radio', { name: '无法定位（0）' }))
    expect(screen.queryByRole('button', { name: '测试额度 收起' })).toBeNull()
    expect(screen.getByRole('status').textContent).toBe('显示 0 / 1 个字段')
  })

  it.each(['decision', 'machine'])('未编辑时保留%s来源定位', mode => {
    const doc = material('100', false), locate = vi.fn()
    if (mode === 'machine') delete doc.field_decisions
    else doc.field_sources = { amount: newSource } // Keep the existing unedited decision priority.
    render(<ParsingEvidencePanel documents={[doc]} onLocate={locate} />)
    expand()
    fireEvent.click(screen.getByRole('button', { name: '查看原文' }))
    expect(locate).toHaveBeenCalledExactlyOnceWith(target(oldSource))
    expect(screen.getByText('1 个字段 · 1 项待核实 · 0 项无法定位')).toBeTruthy()
  })

  it('当前值无来源不删除原机器候选的独立原文定位', () => {
    const doc = material(), locate = vi.fn()
    doc.fields._parsing.fields.amount.machine.candidates = [{ value: '100', raw_value: '原件旧值100',
      evidence: [{ doc_code: doc.doc_code, text: '原件旧值100', source: oldSource, citation_status: 'verified' }] }]
    render(<ParsingEvidencePanel documents={[doc]} onLocate={locate} />)
    expand()
    const main = document.querySelector('.field-row-main') as HTMLElement
    expect(within(main).getAllByRole('button', { name: '查看原文' })).toHaveLength(1)
    expect(within(main).getByRole('button', { name: '查看原文' })).toBeTruthy()
    fireEvent.click(screen.getByText('候选原文与来源（1）'))
    const evidence = document.querySelector('.field-row-candidate-evidence') as HTMLElement
    expect(within(evidence).getByText('原件旧值100')).toBeTruthy()
    fireEvent.click(within(evidence).getByRole('button', { name: '查看原文' }))
    expect(locate).toHaveBeenCalledExactlyOnceWith({ doc_id: doc.id, doc_code: doc.doc_code, type_code: doc.type_code,
      pdf_file: doc.pdf_file, page: oldSource.page, bbox: oldSource.bbox,
      quote: '原件旧值100', citation_status: 'verified', citation_note: undefined })
  })

  it('原句及细来源锚点保留，不用显示工作值改写引文', () => {
    const doc = material('200'), locate = vi.fn()
    const source = { ...newSource, quote: 'TWO HUNDRED ONLY', source_sha256: 'a'.repeat(64),
      cell_id: 'selected-cell', text_range: [0, 16] }
    doc.field_sources = { amount: source }
    render(<ParsingEvidencePanel documents={[doc]} onLocate={locate} />)
    expand()
    fireEvent.click(screen.getByRole('button', { name: '查看原文' }))
    expect(locate).toHaveBeenCalledExactlyOnceWith(target(source))
  })
})
