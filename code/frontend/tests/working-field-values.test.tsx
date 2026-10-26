import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ParsingEvidencePanel from '@/views/task-object/ParsingEvidencePanel'
import type { DocumentOut } from '@/types'

describe('当前工作值与核实状态分离', () => {
  it('展示并编辑AI工作值，冲突、提醒和缺BBox不清空值或禁用修改', () => {
    const document: DocumentOut = {
      id: 1, doc_code: 'FOL-1', type_code: 'FACILITY_LETTER', pdf_file: 'uploads/test/fol.pdf',
      fields: { _parsing: { fields: { amount: { final_value: '99', machine: {
        key: 'amount', label: '额度', kind: 'number', value: null, confidence: 0,
        candidates: [], issues: ['CONFLICTING_VALUES'],
      } } } } },
      field_decisions: { amount: { value: '90071992547409.93', suggested_value: '98',
        value_origin: 'ai', verification_status: 'conflict', reason: '选取本次适用额度',
        reminder: '核对另一授信品种', source: null } },
    }
    const edit = vi.fn(), locate = vi.fn()
    render(<ParsingEvidencePanel documents={[document]} onEditField={edit} onLocate={locate} />)
    expect(screen.getByText('90071992547409.93')).toBeTruthy()
    expect(screen.queryByText('99')).toBeNull()
    expect(screen.getByText(/AI/)).toBeTruthy()
    expect(screen.getByText('候选冲突')).toBeTruthy()
    expect(screen.getByText('提醒：核对另一授信品种')).toBeTruthy()
    expect(screen.getByText('无法定位')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /修改/ }))
    expect(edit).toHaveBeenCalledWith(document, expect.objectContaining({ value: '90071992547409.93', status: 'conflict' }))
    fireEvent.click(screen.getByRole('button', { name: '查看原件' }))
    expect(locate).toHaveBeenCalledWith(expect.objectContaining({ pdf_file: 'uploads/test/fol.pdf' }))
    expect(locate.mock.calls[0][0].bbox).toBeUndefined()
  })

  it('保留当前版本显式null，不用旧候选冒充工作值；无旧回执时仍展示新DTO', () => {
    render(<ParsingEvidencePanel documents={[{ id: 2, doc_code: 'FOL-2', type_code: 'FACILITY_LETTER',
      fields: {}, field_decisions: { purpose: { value: null, suggested_value: '旧候选',
        value_origin: 'unknown', verification_status: 'missing' } } }]} onLocate={vi.fn()} />)
    expect(screen.getByText('未识别到')).toBeTruthy()
    expect(screen.getByText(/来源未知/)).toBeTruthy()
    expect(screen.getByText('purpose')).toBeTruthy()
  })
})
