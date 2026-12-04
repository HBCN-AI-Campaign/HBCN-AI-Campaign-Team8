import { fireEvent, render, renderHook, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { BusinessReviewFinding, BusinessReviewRun, TaskDetail } from '@/types'
import { syntheticFinding, syntheticRun } from './fixtures/synthetic-review'
import GuaranteeReviewSummary from '@/review-config/GuaranteeReviewSummary'
import { summaryBySubject, summaryDisplayText } from '@/views/task-object/PaymentReviewSummary'
import { findingReferencesDocument, findingsForScopeWithChecks } from '@/views/task-object/reviewRisk'
import { usePdfLocator } from '@/views/task-object/hooks/usePdfLocator'

const findings = ['甲公司', '乙公司'].map((name, index) => ({
  ...syntheticFinding('needs_review'), risk_level: 'medium' as const, rule_id: 'CGT_RULE_1', rule_name: '保证责任核对',
  finding_id: `CGT_RULE_1__subject${index}`, subject_id: `subject${index}`, subject_label: name,
  document_ids: [index + 1, 3], evidence: [], related_fields: [], reason: `${name}原始模型详细结论`,
}))
const item = (key: string, ids: string[], reason = `摘要 ${key}`) => ({ key, title: key, reason, actions: [], finding_ids: ids, status: 'needs_review', risk_level: 'medium' as const })
const sections = [{ key: 'general', items: findings.map(row => item(row.finding_id, [row.finding_id])), technical_count: 12, message: '', status_counts: {} }]
const review = (rows: BusinessReviewFinding[] = findings, summarySections = sections) => ({ ...syntheticRun, findings: rows, review_summary: { schema: 'test', sections: summarySections } }) as BusinessReviewRun

it('retains both subject identities and saved material scopes', () => {
  expect(findingsForScopeWithChecks(findings, [], {})).toHaveLength(2)
  expect(findingsForScopeWithChecks(findings, [], { docId: 2 })).toEqual([findings[1]])
  expect(findingsForScopeWithChecks(findings, [], { docId: 3 })).toHaveLength(2)
  expect(findingReferencesDocument({ ...findings[0], document_ids: [], subject_scope: { document_ids: [8] } }, 8)).toBe(true)
})

it('renders stored summary items through the mature renderer, not every raw finding or rule body', () => {
  const open = vi.fn(), details = vi.fn()
  const rows = [...findings, { ...findings[0], finding_id: 'raw-only', reason: '不在摘要的原始结论' }]
  const { container } = render(<GuaranteeReviewSummary review={review(rows)} selectedId={null} documents={[]} onFinding={open} onDetails={details} />)
  expect(container.querySelector('.prs-primary-actions')).toBeTruthy()
  expect(container.querySelectorAll('.prs-issue-card')).toHaveLength(2)
  expect(screen.getByText('甲公司')).toBeTruthy()
  expect(screen.getByText('乙公司')).toBeTruthy()
  expect(screen.queryByText('不在摘要的原始结论')).toBeNull()
  expect(screen.queryByText('适用规则')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: /中风险 摘要 CGT_RULE_1__subject1/ }))
  expect(open).toHaveBeenCalledWith(findings[1])
  fireEvent.click(screen.getByRole('button', { name: '深度思考' }))
  expect(details).toHaveBeenCalledOnce()
  expect(screen.getByText('部分检查尚未完成，已有结果及执行说明见审核明细。')).toBeTruthy()
})

it('keeps multi-subject and missing identity summary items whole and case-wide', () => {
  const source = [{ ...sections[0], items: [item('a', [findings[0].finding_id]), item('b', [findings[1].finding_id]),
    item('shared', findings.map(row => row.finding_id)), item('unknown', ['missing'])] }]
  const grouped = summaryBySubject(source, findings, null)
  expect(grouped.map(group => [group.key, group.items.map(row => row.key)])).toEqual([
    ['subject:subject0', ['a']], ['subject:subject1', ['b']], ['case', ['shared', 'unknown']],
  ])
  expect(summaryBySubject(source, findings, 2).flatMap(group => group.items.map(row => row.key))).toEqual(['b', 'shared'])
  expect(source[0].items).toHaveLength(4)
})

it('keeps summary risk ranking, low folding and exact multi-finding navigation', () => {
  const rows = [{ ...findings[0], risk_level: 'low' }, { ...findings[1], risk_level: 'high', subject_id: 'subject0', subject_label: '甲公司' }] as BusinessReviewFinding[]
  const choose = vi.fn()
  const { container } = render(<GuaranteeReviewSummary review={review(rows)} selectedId={null} documents={[]}
    onFinding={vi.fn()} onFindings={choose} onDetails={vi.fn()} />)
  expect(container.querySelector('.prs-issue-card .prs-risk')?.textContent).toBe('高风险')
  expect(screen.getByText('低风险其他项 1 项').closest('details')?.open).toBe(false)
  fireEvent.click(screen.getByRole('button', { name: /高风险 摘要 CGT_RULE_1__subject1/ }))
  expect(choose).toHaveBeenLastCalledWith([findings[1].finding_id])
})

it('maps identifiers only from actual unambiguous catalogs, leaving original text and gaps intact', () => {
  const catalog = [{ code: 'DOC_A', label: '翻译材料', fields: [{ key: 'translation_required', label: '是否需要译本' }] }]
  const original = '缺少DOC_A文件及translation_required适用性字段，无法完成；UNKNOWN保留。'
  expect(summaryDisplayText(original, catalog, [])).toBe('缺少翻译材料文件及是否需要译本适用性字段，无法完成；UNKNOWN保留。')
  expect(original).toContain('DOC_A')
  expect(summaryDisplayText('translation_required', [...catalog, { code: 'DOC_B', label: '其他', fields: [{ key: 'translation_required', label: '另一含义' }] }], [])).toBe('translation_required')
})

it.each(['CGT_GUARANTEE', 'PG_GUARANTEE'])('opens a %s original through the existing PDF locator', type => {
  const detail = { task_code: 'ISOLATED', documents: [{ id: 9, doc_code: `${type}-1`, type_code: type, pdf_file: 'uploads/isolated.pdf', fields: {} }] } as TaskDetail
  const { result } = renderHook(() => usePdfLocator(detail, { info: vi.fn() } as never))
  fireEvent.click(render(<button onClick={() => result.current.viewDoc(9)}>原件</button>).getByText('原件'))
  expect(result.current.pdfVisible).toBe(true)
  expect(result.current.pdfSource).toMatchObject({ type_code: type, pdf_file: 'uploads/isolated.pdf', page: 1 })
})
