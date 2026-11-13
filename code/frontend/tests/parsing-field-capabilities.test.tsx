import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import ParsingEvidencePanel from '@/views/task-object/ParsingEvidencePanel'
import type { DocumentOut } from '@/types'

function material(key = 'amount', value: unknown = '100'): DocumentOut {
  return { id: 12, doc_code: 'CAPABILITY-TEST', type_code: 'FACILITY_LETTER', pdf_file: 'synthetic.pdf',
    fields: { _parsing: { fields: { [key]: { machine: { key, label: '测试字段', value, kind: 'text', confidence: 0 } } } } },
    field_decisions: { [key]: { working_value: value, value_origin: 'ai', verification_status: 'needs_review' } } }
}
function expand() { fireEvent.click(screen.getByRole('button', { name: '测试字段 展开' })) }

describe('识别字段写入能力', () => {
  it.each(['save', 'confirm'])('%s等待实际回执时显示忙碌并阻止重复提交，编辑不被禁用', async mode => {
    let finish!: () => void
    const command = vi.fn(() => new Promise<void>(resolve => { finish = resolve }))
    const props = mode === 'save' ? { onSaveField: command } : { onConfirmField: command }
    render(<ParsingEvidencePanel documents={[material()]} onLocate={vi.fn()} {...props} />)
    expand()
    if (mode === 'save') fireEvent.change(screen.getByLabelText('测试字段 当前值'), { target: { value: '200' } })
    const button = screen.getByRole('button', { name: mode === 'save' ? /^保\s*存$/ : /^确\s*认$/ })
    fireEvent.click(button)
    expect(button.classList.contains('ant-btn-loading')).toBe(true)
    fireEvent.click(button)
    expect(command).toHaveBeenCalledOnce()
    if (mode === 'save') {
      fireEvent.change(screen.getByLabelText('测试字段 当前值'), { target: { value: '300' } })
      expect((screen.getByLabelText('测试字段 当前值') as HTMLTextAreaElement).value).toBe('300')
    }
    finish()
    await waitFor(() => expect(button.classList.contains('ant-btn-loading')).toBe(false))
  })
  it.each([['amount', '100'], ['currencies', ['USD', 'CNY']], ['facility_limits', [{ facility_name: '测试额度', amount: '100', currency: 'USD' }]]])(
    '没有写回调时%s只读，保留原件和相关核对', (key, value) => {
      const locate = vi.fn(), related = vi.fn()
      render(<ParsingEvidencePanel documents={[material(key as string, value)]} onLocate={locate} onRelatedReview={related} />)
      expand()
      expect(document.querySelectorAll('.field-row-body input, .field-row-body textarea')).toHaveLength(0)
      expect(screen.queryByRole('button', { name: /^确\s*认$/ })).toBeNull()
      expect(screen.queryByText('待保存')).toBeNull()
      expect(screen.queryByText(/改完点确认/)).toBeNull()
      fireEvent.click(screen.getByRole('button', { name: '查看原件' }))
      fireEvent.click(screen.getByRole('button', { name: '查看相关核对' }))
      expect(locate).toHaveBeenCalledOnce(); expect(related).toHaveBeenCalledOnce()
    },
  )
  it('仅保存能力编辑后提供保存，未编辑不提供确认', async () => {
    const save = vi.fn()
    render(<ParsingEvidencePanel documents={[material()]} onLocate={vi.fn()} onSaveField={save} />)
    expand()
    expect(screen.queryByRole('button', { name: /^确\s*认$/ })).toBeNull()
    fireEvent.change(screen.getByLabelText('测试字段 当前值'), { target: { value: '200' } })
    fireEvent.click(screen.getByRole('button', { name: /^保\s*存$/ }))
    expect(save).toHaveBeenCalledWith(expect.anything(), expect.anything(), '200')
    await waitFor(() => expect(screen.queryByText('待保存')).toBeNull())
  })
  it('仅确认能力只读，但原确认回调正常', () => {
    const confirm = vi.fn()
    render(<ParsingEvidencePanel documents={[material()]} onLocate={vi.fn()} onConfirmField={confirm} />)
    expand()
    expect(document.querySelectorAll('.field-row-body input, .field-row-body textarea')).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: /^确\s*认$/ }))
    expect(confirm).toHaveBeenCalledOnce()
  })
  it('两能力齐全仍保存更正，保存失败保留草稿', async () => {
    const save = vi.fn().mockRejectedValue(new Error('synthetic save failed')), confirm = vi.fn()
    render(<ParsingEvidencePanel documents={[material()]} onLocate={vi.fn()} onSaveField={save} onConfirmField={confirm} />)
    expand()
    fireEvent.change(screen.getByLabelText('测试字段 当前值'), { target: { value: '200' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    await waitFor(() => expect(save).toHaveBeenCalledOnce())
    expect((screen.getByLabelText('测试字段 当前值') as HTMLTextAreaElement).value).toBe('200')
    expect(screen.getByText('待保存')).toBeTruthy(); expect(confirm).not.toHaveBeenCalled()
  })
  it('同实例失去保存能力时显示服务器值，不显示旧草稿', () => {
    const doc = material(), props = { documents: [doc], onLocate: vi.fn() }
    const { rerender } = render(<ParsingEvidencePanel {...props} onSaveField={vi.fn()} />)
    expand()
    fireEvent.change(screen.getByLabelText('测试字段 当前值'), { target: { value: '200' } })
    rerender(<ParsingEvidencePanel {...props} />)
    expect(document.querySelectorAll('.field-row-body input, .field-row-body textarea')).toHaveLength(0)
    expect(screen.queryByText('待保存')).toBeNull()
    expect(screen.queryByText('200')).toBeNull()
    expect(screen.getAllByText('100').length).toBeGreaterThan(0)
  })
  it('保存中的后续更正不会被旧成功回执清空', async () => {
    let finish!: () => void
    const save = vi.fn(() => new Promise<void>(resolve => { finish = resolve }))
    render(<ParsingEvidencePanel documents={[material()]} onLocate={vi.fn()} onSaveField={save} onConfirmField={vi.fn()} />)
    expand()
    fireEvent.change(screen.getByLabelText('测试字段 当前值'), { target: { value: '200' } })
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    fireEvent.change(screen.getByLabelText('测试字段 当前值'), { target: { value: '300' } })
    finish()
    await waitFor(() => expect(screen.getByText('待保存')).toBeTruthy())
    expect((screen.getByLabelText('测试字段 当前值') as HTMLTextAreaElement).value).toBe('300')
  })
})
