import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ParsingEvidencePanel from '@/views/task-object/ParsingEvidencePanel'
import type { DocumentOut } from '@/types'

/** 全部核对完的材料默认收成一行，点开材料头才展开里面的字段。 */
function openDoc(code: string) {
  fireEvent.click(screen.getByRole('button', { name: new RegExp(code) }))
}

describe('当前工作值与核实状态分离', () => {
  it('历史保存来源不冒充已完成人工确认', () => {
    render(<ParsingEvidencePanel documents={[{ id: 43, doc_code: 'SAVED-AMOUNT', type_code: 'PAYMENT_INSTRUCTION',
      fields: { _field_edits: [{ field_key: 'amount', old_value: '100', value: '100' }] },
      field_decisions: { amount: { value: '100', value_origin: 'human', verification_status: 'accepted' } } }]} onLocate={vi.fn()} />)
    openDoc('SAVED-AMOUNT')
    // 来源标签（人工保存 / AI / OCR）已收掉——它和状态框说的是同一件事（2.6.17）。
    // 语义靠状态框守：有保存记录但规则采信，就是「已识别」，不能说成「人工确认」。
    expect(screen.queryByText(/^人工保存/)).toBeNull()
    expect(screen.getByText('已识别')).toBeTruthy()
    expect(screen.queryByText('人工确认')).toBeNull()
  })
  it('AI verified只显示AI已核对和自报置信度，不冒充人工核实', () => {
    render(<ParsingEvidencePanel documents={[{ id: 40, doc_code: 'AI-DATE', type_code: 'DRAWDOWN_INSTRUCTION',
      fields: {}, field_decisions: { date: { value: '2026-01-01', value_origin: 'ai',
        verification_status: 'verified', confidence: 0.95 } } }]} onLocate={vi.fn()} />)
    openDoc('AI-DATE')
    expect(screen.getByText('AI已核对')).toBeTruthy()
    // 置信度不再带「AI · 自报」前缀（状态框已经说明是谁核对的），只留数字
    expect(screen.getByText('置信度 95%')).toBeTruthy()
    expect(screen.queryByText('已核实')).toBeNull()
    expect(screen.queryByText('人工确认')).toBeNull()
    expect(screen.getByText('2026-01-01')).toBeTruthy()
  })

  it('真实人工确认状态与AI字段核对分开显示', () => {
    render(<ParsingEvidencePanel documents={[{ id: 41, doc_code: 'HUMAN-DATE', type_code: 'DRAWDOWN_INSTRUCTION',
      fields: {}, field_decisions: { date: { value: '2026-01-01', value_origin: 'human',
        verification_status: 'confirmed' } } }]} onLocate={vi.fn()} />)
    openDoc('HUMAN-DATE')
    expect(screen.getByText('人工确认')).toBeTruthy()
    expect(screen.queryByText('AI已核对')).toBeNull()
  })

  it('代码verified保留系统核对来源，不冒充AI或人工', () => {
    render(<ParsingEvidencePanel documents={[{ id: 42, doc_code: 'CODE-DATE', type_code: 'DRAWDOWN_INSTRUCTION',
      fields: {}, field_decisions: { date: { value: '2026-01-01', value_origin: 'code',
        verification_status: 'verified' } } }]} onLocate={vi.fn()} />)
    openDoc('CODE-DATE')
    expect(screen.getByText('系统已核对')).toBeTruthy()
    expect(screen.queryByText('AI已核对')).toBeNull()
    expect(screen.queryByText('人工确认')).toBeNull()
  })

  it('展示并编辑AI工作值，冲突、提醒和缺BBox不清空值也不禁用在位修改', async () => {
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
    const save = vi.fn(), locate = vi.fn()
    render(<ParsingEvidencePanel documents={[document]} onSaveField={save} onLocate={locate} />)
    expect(screen.getAllByText('90071992547409.93').length).toBeGreaterThan(0)
    expect(screen.queryByText('99')).toBeNull()
    expect(screen.getByText('置信度 0%')).toBeTruthy()
    expect(screen.getByText('候选冲突')).toBeTruthy()
    // 两区都默认折叠，点开这一条才看得到理由区和编辑框
    fireEvent.click(screen.getByRole('button', { name: '额度 展开' }))
    // 判定说明是一段话：判定原因和提醒拼在一起，不再单独挂"提醒："标签
    expect(screen.getByText('选取本次适用额度 核对另一授信品种')).toBeTruthy()
    expect(screen.getByText('无法定位到页')).toBeTruthy()
    // 值就在当前值这一格改，右下角只有「确认」这一个动作
    const input = screen.getByLabelText('额度 当前值') as HTMLTextAreaElement
    expect(input.value).toBe('90071992547409.93')
    fireEvent.change(input, { target: { value: '90071992547409.93' } })
    expect(screen.queryByText('待保存')).toBeNull()   // 没真改动就不算脏
    fireEvent.change(input, { target: { value: '88' } })
    expect(screen.getByText('待保存')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    expect(save).toHaveBeenCalledWith(document, expect.objectContaining({ key: 'amount', status: 'conflict' }), '88')
    fireEvent.click(screen.getByRole('button', { name: '查看原件' }))
    expect(locate).toHaveBeenCalledWith(expect.objectContaining({ pdf_file: 'uploads/test/fol.pdf' }))
    expect(locate.mock.calls[0][0].bbox).toBeUndefined()
  })

  it('保留当前版本显式null，不用旧候选冒充工作值；无旧回执时仍展示新DTO', () => {
    render(<ParsingEvidencePanel documents={[{ id: 2, doc_code: 'FOL-2', type_code: 'FACILITY_LETTER',
      fields: {}, field_decisions: { purpose: { value: null, suggested_value: '旧候选',
        value_origin: 'unknown', verification_status: 'missing' } } }]} onLocate={vi.fn()} />)
    // 空值也是合法结果：摘要写「（空）」，编辑框照样能填
    expect(screen.getByText('（空）')).toBeTruthy()
    expect(screen.getByText('未识别')).toBeTruthy()
    expect(screen.getByText('purpose')).toBeTruthy()
  })
})
