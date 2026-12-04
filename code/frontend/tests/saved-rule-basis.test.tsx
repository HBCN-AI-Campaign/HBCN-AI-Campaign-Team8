import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import SavedRuleBasis, { savedRuleSources } from '@/review-config/SavedRuleBasis'
import { syntheticFinding } from './fixtures/synthetic-review'

const finding = { ...syntheticFinding('needs_review'), rule_revision: {
  rule_id: 'SAVED_RULE', version: 7, description: '本次已存规则正文', ai_prompt: '本次提示',
  source_mapping: { status: 'mapped', source_file: 'configuration-source',
    source_definition: { sourceIds: ['source-a', 'source-b'], sourceDirectionConfirmed: true },
    mapping_rows: [{ id: 'source-a', name: '材料要求候选', reference: '来源表!C4:F8',
      disposition: 'candidate', approvalRef: null, reason: '用于隔离验收，正式业务批准另行记录。' }],
  },
} }

it('separates the saved execution rule from candidate declarations and retrieval receipts', () => {
  render(<SavedRuleBasis finding={finding} />)
  expect(screen.getByText('本次实际采用规则快照')).toBeTruthy()
  expect(screen.getByText('SAVED_RULE · 版本 7')).toBeTruthy()
  expect(screen.getByText('本次已存规则正文')).toBeTruthy()
  expect(screen.getByText('材料要求候选 · 编号：source-a')).toBeTruthy()
  expect(screen.getByText('来源审核状态：候选来源')).toBeTruthy()
  expect(screen.getByText('声明位置：来源表!C4:F8')).toBeTruthy()
  expect(screen.getByText(/不证明已检索到来源正文/)).toBeTruthy()
  expect(screen.queryByText('来源审核状态：记录为已批准')).toBeNull()
  expect(screen.getByText('来源名称未记录 · 编号：source-b')).toBeTruthy()
  expect(screen.getAllByText('批准凭据：未记录')).toHaveLength(2)
})

it('reads only saved source metadata and retains unknown approval state as unrecorded', () => {
  expect(savedRuleSources(finding)).toEqual([
    { id: 'source-a', name: '材料要求候选', reference: '来源表!C4:F8', disposition: 'candidate', reason: '用于隔离验收，正式业务批准另行记录。', approvalRef: '' },
    { id: 'source-b', name: '', reference: '', disposition: '', reason: '', approvalRef: '' },
  ])
  expect(finding.rule_revision.source_mapping.mapping_rows[0].approvalRef).toBeNull()
})

it('does not invent sources or use current rules when an old finding has no snapshot', () => {
  render(<SavedRuleBasis finding={syntheticFinding('pass')} />)
  expect(screen.getByText('本项未保存规则版本正文，不能以当前规则代替本次审核依据。')).toBeTruthy()
  expect(screen.queryByLabelText('规则声明来源')).toBeNull()
})

it('keeps the saved execution JSON in collapsed technical details and preserves surrounding guidance', () => {
  const definition = '{"id":"R1","inputs":[{"label":"含有 } 的文字"}]}'
  render(<SavedRuleBasis finding={{ ...finding, rule_revision: { ...finding.rule_revision,
    ai_prompt: `检查材料。\n执行定义与适用条件：${definition}\n保留后续提示。`,
  } }} />)
  expect(screen.getByText('AI检查提示：检查材料。 保留后续提示。')).toBeTruthy()
  const technical = screen.getByText('执行定义（技术详情）').closest('details')
  expect(technical?.open).toBe(false)
  expect(technical?.querySelector('pre')?.textContent).toBe(definition)
  expect(screen.getByText('本次已存规则正文')).toBeTruthy()
})
