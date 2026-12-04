import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import Team9ReportView from '@/views/task-object/Team9ReportView'
import type { BusinessReviewRun, DocumentOut } from '@/types'

const props = { code: 'isolated-report-group', documents: [{ id: 1, doc_code: 'GUARANTEE-1', type_code: 'GUARANTEE' }] as DocumentOut[],
  documentTypes: [], guarantee: true, section: 'report' as const, onSectionChange: () => {}, onLocate: () => {},
  onReturnToFields: () => {}, onFinding: () => {}, statusLabel: '待处理', canWriteOperations: true }
const revision = { rule_id: 'pg_bank_4', rule_set_id: 'guarantee_personal', version: 1,
  content_hash: '4000e1fab1372aaa259e89cd71588b57a50eae0802d6e66513fcac4804a4564b',
  source_rule: { applicability: { fieldId: 'material:pg_guarantee', equals: true } } }
function finding(id: string, ruleRevision: object) {
  return { finding_id: id, rule_id: 'pg_bank_4', rule_name: id, tier: 'business', dimension: 'A', status: 'fail', raw_status: 'fail',
    subject_id: null, subject_label: null, document_ids: [1], evidence: [], rule_revision: ruleRevision }
}

describe('Team9 report operation groups', () => {
  it('groups known-material findings with absent object identity, while unknown targets remain read-only', () => {
    const current = { run_id: 5, input_hash: 'fixture', is_current: true,
      findings: [finding('known-1', revision), finding('known-2', revision), finding('unknown', { ...revision, content_hash: 'unmatched' })] } as BusinessReviewRun
    render(<Team9ReportView {...props} review={current} />)
    expect(screen.getByText('个人保证书 · 对象未明确 · 2 项')).toBeTruthy()
    expect(screen.getAllByRole('button', { name: '记录本组' })).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: /材料未明确／全案/ }))
    expect(screen.getByText('材料目标未明确 · 1 项')).toBeTruthy()
    expect(screen.getByText('目标未明确，仅供查看')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '记录本组' })).toBeNull()
  })
})
