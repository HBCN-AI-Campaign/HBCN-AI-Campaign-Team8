import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import TaskReviewConfig from '@/review-config/TaskReviewConfig'
import GuaranteeSubjects from '@/review-config/GuaranteeSubjects'
import ReviewOptions from '@/review-config/ReviewOptions'
import { reviewConfigApi } from '@/review-config/api'

vi.mock('@/review-config/api', () => ({ reviewConfigApi: { get: vi.fn(), save: vi.fn(), subjects: vi.fn(), saveSubjects: vi.fn() } }))

const base = { rule_set_id: 'guarantee_personal', assistant_fill_enabled: false, privacy_enabled: false }

describe('review configuration controls', () => {
  beforeEach(() => vi.resetAllMocks())
  it('keeps filling and masking independent and does not label filling as verification', () => {
    const change = vi.fn()
    render(<ReviewOptions value={base} onChange={change} />)
    fireEvent.click(screen.getByRole('switch', { name: '允许助手填写' }))
    expect(change).toHaveBeenLastCalledWith({ assistant_fill_enabled: true })
    fireEvent.click(screen.getByRole('switch', { name: '审核前脱敏' }))
    expect(change).toHaveBeenLastCalledWith({ privacy_enabled: true })
    expect(screen.getByText(/仍由人工核实/)).toBeTruthy()
  })
  it('retains the server state after a failed switch save', async () => {
    vi.mocked(reviewConfigApi.get).mockResolvedValue(base)
    vi.mocked(reviewConfigApi.save).mockRejectedValue(new Error('offline'))
    render(<TaskReviewConfig code="2026-0007" canEdit />)
    expect(screen.queryByRole('switch', { name: '允许助手填写' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '审核设置' }))
    const toggle = await screen.findByRole('switch', { name: '允许助手填写' })
    fireEvent.click(toggle)
    await screen.findByText('offline')
    expect(toggle.getAttribute('aria-checked')).toBe('false')
    expect(screen.queryByText(/选项已保存/)).toBeNull()
  })
  it('does not apply a prior case response after navigation', async () => {
    let finish!: (value: typeof base) => void
    vi.mocked(reviewConfigApi.get).mockImplementation(code => code === 'old'
      ? new Promise(resolve => { finish = resolve }) : Promise.resolve({ ...base, privacy_enabled: true }))
    const { rerender } = render(<TaskReviewConfig code="old" canEdit />)
    fireEvent.click(screen.getByRole('button', { name: '审核设置' }))
    rerender(<TaskReviewConfig code="new" canEdit />)
    await waitFor(() => expect(screen.getByRole('switch', { name: '审核前脱敏' }).getAttribute('aria-checked')).toBe('true'))
    await act(async () => { finish({ ...base, privacy_enabled: false }) })
    await waitFor(() => expect(screen.getByRole('switch', { name: '审核前脱敏' }).getAttribute('aria-checked')).toBe('true'))
  })
  it('ignores a save response from the prior case and preserves the new case settings', async () => {
    let finish!: (value: typeof base) => void
    vi.mocked(reviewConfigApi.get).mockImplementation(code => Promise.resolve({ ...base, privacy_enabled: code === 'new' }))
    vi.mocked(reviewConfigApi.save).mockImplementation(() => new Promise(resolve => { finish = resolve }))
    const changed = vi.fn()
    const { rerender } = render(<TaskReviewConfig code="old" canEdit onChanged={changed} />)
    fireEvent.click(screen.getByRole('button', { name: '审核设置' }))
    fireEvent.click(await screen.findByRole('switch', { name: '允许助手填写' }))
    expect(reviewConfigApi.save).toHaveBeenCalledWith('old', { assistant_fill_enabled: true })
    rerender(<TaskReviewConfig code="new" canEdit onChanged={changed} />)
    await waitFor(() => expect(screen.getByRole('switch', { name: '审核前脱敏' }).getAttribute('aria-checked')).toBe('true'))
    await act(async () => { finish({ ...base, assistant_fill_enabled: true }) })
    await waitFor(() => expect(screen.getByRole('switch', { name: '允许助手填写' }).getAttribute('aria-checked')).toBe('false'))
    expect(changed).not.toHaveBeenCalled()
    expect(screen.queryByText(/选项已保存/)).toBeNull()
  })
  it('keeps person-owned, shared and unassigned material visible separately', async () => {
    vi.mocked(reviewConfigApi.subjects).mockResolvedValue({ subjects: [
      { id: 'A', name: '甲', role: 'personal_guarantee', document_ids: [1] },
      { id: 'B', name: '乙', role: 'personal_guarantee', document_ids: [2] },
    ], shared_document_ids: [3] })
    const docs = [1, 2, 3, 4].map(id => ({ id, doc_code: `DOC-${id}`, type_code: 'NOTE', fields: {}, pdf_file: `${id}.pdf` }))
    const open = vi.fn()
    render(<GuaranteeSubjects code="case" documents={docs} canEdit={false} onSelect={vi.fn()} onOpenOriginal={open} onUpdated={vi.fn()} />)
    await screen.findByText('甲')
    expect(screen.getByText('乙')).toBeTruthy()
    expect(screen.getByText('共用材料')).toBeTruthy()
    expect(screen.getByText('未分配材料')).toBeTruthy()
    expect(screen.queryByText('调整主体关联')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '打开原件：DOC-1' }))
    expect(open).toHaveBeenCalledWith(1)
  })
  it('shows original filenames, AI reminders and aliases without requesting confirmation', async () => {
    vi.mocked(reviewConfigApi.subjects).mockResolvedValue({ source: 'ai', confirmed: false,
      reminder: ['别名尚待核对'], subjects: [{ id: 'A', name: '甲公司', aliases: ['Company A'],
        role: 'corporate_guarantee', document_ids: [1, 2] }], shared_document_ids: [],
      available_documents: [1, 2].map(id => ({ id, doc_code: `CGT-${id}`, type_code: 'CGT_GUARANTEE', label: `CGT-${id}` })) })
    const docs = [
      { id: 1, doc_code: 'CGT-1', type_code: 'CGT_GUARANTEE', fields: { _parsing_current: { source_filename: '公司保证书.pdf' }, _parsing: { source_filename: '旧名称.pdf' } } },
      { id: 2, doc_code: 'CGT-2', type_code: 'CGT_RESOLUTION', fields: { _parsing: { source_filename: '董事会决议.pdf' } } },
    ]
    render(<GuaranteeSubjects code="case" documents={docs} canEdit={false} onSelect={vi.fn()} onOpenOriginal={vi.fn()} onUpdated={vi.fn()} />)
    await screen.findByText('AI关联建议')
    expect(screen.getByText('别名尚待核对')).toBeTruthy()
    fireEvent.click(screen.getByText('查看关联说明'))
    expect(screen.getByText(/别名：Company A/)).toBeTruthy()
    expect(screen.getByTitle('公司保证书.pdf')).toBeTruthy()
    expect(screen.getByTitle('董事会决议.pdf')).toBeTruthy()
    expect(screen.queryByText('CGT-1')).toBeNull()
    expect(screen.queryByText('旧名称.pdf')).toBeNull()
  })
  it('distinguishes manually adjusted associations', async () => {
    vi.mocked(reviewConfigApi.subjects).mockResolvedValue({ source: 'operator', confirmed: true,
      subjects: [], shared_document_ids: [] })
    render(<GuaranteeSubjects code="case" documents={[]} canEdit={false} onSelect={vi.fn()} onOpenOriginal={vi.fn()} onUpdated={vi.fn()} />)
    await screen.findByText('人工已调整')
    expect(screen.queryByText('AI关联建议')).toBeNull()
  })
})
