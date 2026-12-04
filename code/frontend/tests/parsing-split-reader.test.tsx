import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ParsingEvidencePanel from '@/views/task-object/ParsingEvidencePanel'
import type { DocumentOut } from '@/types'

describe('同屏识别字段与原件联动', () => {
  it.each([false, true])('选择字段保留当前来源，人工更正无来源不借用旧框（edited=%s）', edited => {
    const source = { page: 3, bbox: [.1, .2, .3, .4] }
    const text = '完整条款内容'.repeat(30)
    const document: DocumentOut = { id: 8, doc_code: 'READER-8', type_code: 'PG_GUARANTEE', pdf_file: 'real-reference.pdf',
      fields: { ...(edited ? { _field_edits: [{ field_key: 'terms' }] } : {}),
        _parsing: { fields: { terms: { machine: { key: 'terms', label: '保证条款', value: text, kind: 'text', confidence: .8, source } } } } },
      field_sources: {}, field_decisions: { terms: { working_value: text, value_origin: edited ? 'human' : 'ai', verification_status: 'accepted', source } } }
    const locate = vi.fn()
    render(<ParsingEvidencePanel documents={[document]} onLocate={locate} locateOnSelect />)
    expect(screen.getByText(text)).toBeTruthy()
    expect(screen.getByText('READER-8')).toBeTruthy()
    if (edited) expect(screen.queryByText('识别置信度 80%')).toBeNull()
    else expect(screen.getByText('识别置信度 80%')).toBeTruthy()
    expect(screen.getByText(edited ? '人工保存' : 'AI')).toBeTruthy()
    expect(screen.queryByText(/准确度|准确率/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '保证条款 展开' }))
    expect(locate).toHaveBeenCalledExactlyOnceWith({ ...(edited ? {} : source), doc_id: 8, doc_code: 'READER-8',
      type_code: 'PG_GUARANTEE', field_key: 'terms', pdf_file: 'real-reference.pdf' })
    expect(screen.getByText(edited ? '位置待核实' : '已保存原文区域')).toBeTruthy()
  })
})
