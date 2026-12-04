import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import Team9ReportView from '@/views/task-object/Team9ReportView'
import type { BusinessReviewRun, DocumentOut } from '@/types'
const finding = (id: string, subject: string, status: 'fail' | 'pass', resolved = false) => ({
  finding_id: id, subject_id: subject, subject_label: subject, document_ids: [1], tier: 'business', rule_id: 'same-rule', rule_name: `核对${id}`, dimension: 'A',
  status, raw_status: status, requires_resolution: true, why: `依据 ${subject}`, suggestion: '', evidence: [],
  resolution: resolved ? { action: 'acknowledge', reason: '已核实', actor_id: 1, actor_name: '经办人', recorded_at: '2026-12-04' } : null,
})
const review = { run_id: 5, is_current: true, status: 'needs_review', findings: [finding('a', '主体甲', 'fail', true), finding('b', '主体乙', 'pass')],
  advisories: {}, decision_model: { status: 'completed', threshold: .9 } } as BusinessReviewRun
const docs = [{ id: 1, doc_code: 'GUARANTEE-1', type_code: 'GUARANTEE' }] as DocumentOut[]
const props = { documents: docs, documentTypes: [], guarantee: true, section: 'report' as const, onSectionChange: () => {}, onLocate: () => {}, onReturnToFields: () => {}, statusLabel: '待处理' }
describe('Team9 report projection', () => {
  it('groups by material while preserving subjects and independent recorded disposition', () => {
    const open = vi.fn()
    render(<Team9ReportView {...props} review={review} onFinding={open} />)
    const row = screen.getByText('核对a').closest('tr')!
    expect(within(row).getByText('主体甲')).toBeTruthy()
    expect(within(row).getByText('发现问题')).toBeTruthy()
    expect(within(row).getByText('已记录处置')).toBeTruthy()
    expect(screen.getByText('主体乙')).toBeTruthy()
    fireEvent.click(within(row).getByRole('button', { name: '查看规则与依据' }))
    expect(open).toHaveBeenCalledWith(['a'])
  })
  it('filters only displayed findings and keeps status counts unchanged', () => {
    render(<Team9ReportView {...props} review={review} onFinding={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: '发现问题' }))
    expect(screen.getByText('主体甲')).toBeTruthy()
    expect(screen.queryByText('主体乙')).toBeNull()
    expect(within(screen.getByRole('complementary', { name: '本轮审核概览' })).getByText('检查已完成').closest('div')?.textContent).toContain('1')
  })
  it('reports missing actual run without inventing rows', () => {
    render(<Team9ReportView {...props} review={null} onFinding={() => {}} />)
    expect(screen.getByText('本轮尚无已保存的审核结果')).toBeTruthy()
  })
})
