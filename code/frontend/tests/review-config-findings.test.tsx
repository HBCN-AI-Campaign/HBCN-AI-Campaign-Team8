import { fireEvent, render, renderHook, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { TaskDetail } from '@/types'
import { syntheticFinding } from './fixtures/synthetic-review'
import GuaranteeReviewSummary from '@/review-config/GuaranteeReviewSummary'
import { findingReferencesDocument, findingsForScopeWithChecks } from '@/views/task-object/reviewRisk'
import { findingScopeLabel } from '@/views/task-object/reviewEvidence'
import { usePdfLocator } from '@/views/task-object/hooks/usePdfLocator'
import SavedRuleBasis from '@/review-config/SavedRuleBasis'

const findings = ['甲公司', '乙公司'].map((name, index) => ({
  ...syntheticFinding('pass'), risk_level: 'medium' as const, rule_id: 'CGT_RULE_1', rule_name: '保证责任核对',
  finding_id: `CGT_RULE_1__subject${index}`, subject_id: `subject${index}`, subject_label: name,
  document_ids: [index + 1, 3], evidence: [], related_fields: [], reason: `${name}核对完成`,
}))

it('retains both subjects and scopes by saved material identity even when extraction evidence is absent', () => {
  expect(findingsForScopeWithChecks(findings, [], {})).toHaveLength(2)
  expect(findingsForScopeWithChecks(findings, [], { docId: 2 })).toEqual([findings[1]])
  expect(findingsForScopeWithChecks(findings, [], { docId: 3 })).toHaveLength(2)
  expect(findingReferencesDocument({ ...findings[0], document_ids: [], subject_scope: { document_ids: [8] } }, 8)).toBe(true)
  expect(findingReferencesDocument(findings[0], 2)).toBe(false)
  expect(findingScopeLabel(findings[1])).toBe('乙公司')
})

it('labels same-rule subjects separately and opens the exact selected finding from the summary', () => {
  const open = vi.fn(), details = vi.fn()
  render(<GuaranteeReviewSummary findings={findings} current selectedId={null} documents={[]}
    onFinding={open} onDetails={details} />)
  expect(screen.getByText('甲公司')).toBeTruthy()
  expect(screen.getByText('乙公司')).toBeTruthy()
  fireEvent.click(screen.getAllByRole('button', { name: '保证责任核对' })[1])
  expect(open).toHaveBeenCalledWith(findings[1])
  fireEvent.click(screen.getByRole('button', { name: '查看审核明细' }))
  expect(details).toHaveBeenCalledOnce()
})

it('shows each subject finding’s saved rule revision independently', () => {
  const revised = findings.map((finding, index) => ({ ...finding, rule_revision: {
    rule_id: finding.rule_id, version: index + 2, description: `${finding.subject_label}适用规则正文`,
    ai_prompt: `${finding.subject_label}检查提示`,
  } }))
  render(<GuaranteeReviewSummary findings={revised} current selectedId={null} documents={[]}
    onFinding={vi.fn()} onDetails={vi.fn()} />)
  expect(screen.getByText('CGT_RULE_1 · 版本 2')).toBeTruthy()
  expect(screen.getByText('CGT_RULE_1 · 版本 3')).toBeTruthy()
  expect(screen.getByText('甲公司适用规则正文')).toBeTruthy()
  expect(screen.getByText('乙公司适用规则正文')).toBeTruthy()
})

it('orders current issues by risk, folds low risk and preserves execution failures', () => {
  const rows = [
    { ...findings[0], finding_id: 'low', rule_name: '低风险检查', risk_level: 'low' as const },
    { ...findings[0], finding_id: 'medium', rule_name: '中风险检查' },
    { ...findings[0], finding_id: 'high', rule_name: '高风险检查', risk_level: 'high' as const },
    { ...findings[0], finding_id: 'failed', rule_name: '未完成检查', c1_review: { service_error: 'missing_result' } },
  ]
  const { container } = render(<GuaranteeReviewSummary findings={rows} current selectedId={null} documents={[]}
    onFinding={vi.fn()} onDetails={vi.fn()} />)
  expect([...container.querySelectorAll('[data-finding-id]')].map(item => item.getAttribute('data-finding-id')))
    .toEqual(['high', 'medium', 'failed', 'low'])
  expect(screen.getByRole('button', { name: '未完成检查' })).toBeTruthy()
  const fold = screen.getByText('低风险 1 项').closest('details')!
  expect(fold.open).toBe(false)
  expect(within(fold).getByRole('button', { name: '低风险检查' })).toBeTruthy()
})

it('keeps subjects with the same display name distinct and shows only saved source metadata', () => {
  const rows = findings.map((item, index) => ({ ...item, subject_label: '同名主体', rule_revision: {
    rule_id: item.rule_id, version: index + 2, description: `独立正文${index}`,
    ai_prompt: '', source_mapping: { source_file: `正式规则${index}.xlsx`, source_sheet: '担保', source_row: index + 3 },
  } }))
  render(<GuaranteeReviewSummary findings={rows} current selectedId={null} documents={[]}
    onFinding={vi.fn()} onDetails={vi.fn()} />)
  const groups = screen.getAllByRole('region', { name: '同名主体审核要点' })
  expect(groups).toHaveLength(2)
  expect(within(groups[0]).getByText('独立正文0')).toBeTruthy()
  expect(within(groups[0]).queryByText('独立正文1')).toBeNull()
  expect(within(groups[1]).getByText('规则来源：正式规则1.xlsx · 担保 · 4')).toBeTruthy()
})

it('never replaces a missing saved rule revision with the current rule', () => {
  render(<SavedRuleBasis finding={findings[0]} />)
  expect(screen.getByText('本项未保存规则版本正文，不能以当前规则代替本次审核依据。')).toBeTruthy()
})

it.each(['CGT_GUARANTEE', 'PG_GUARANTEE'])('opens a %s original through the existing PDF locator', type => {
  const detail = { task_code: 'ISOLATED', documents: [{ id: 9, doc_code: `${type}-1`, type_code: type,
    pdf_file: 'uploads/isolated.pdf', fields: {} }] } as TaskDetail
  const { result } = renderHook(() => usePdfLocator(detail, { info: vi.fn() } as never))
  // Hooks expose ordinary viewer state without fetching or calling a model.
  fireEvent.click(render(<button onClick={() => result.current.viewDoc(9)}>原件</button>).getByText('原件'))
  expect(result.current.pdfVisible).toBe(true)
  expect(result.current.pdfSource).toMatchObject({ type_code: type, pdf_file: 'uploads/isolated.pdf', page: 1 })
})
