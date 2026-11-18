import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import RuleDataSources from '@/views/task-object/RuleDataSources'
import type { BusinessReviewFinding } from '@/types'

vi.mock('@/assistant/KnowledgeLibrary', () => ({ KnowledgeSource: ({ source, onClose }: any) =>
  <div role="dialog"><pre>{JSON.stringify(source)}</pre><button onClick={onClose}>关闭来源</button></div> }))

const base: BusinessReviewFinding = { finding_id: 'R1', rule_id: 'R1', rule_name: '名单核对',
  tier: 'strong_rule', dimension: '合规', status: 'needs_review', raw_status: 'warn',
  requires_resolution: true, why: '核实当前主体', suggestion: '', evidence: [] }
const documentId = '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc'
const root = `/api/assistant/v1/rag/library/documents/${documentId}`
const passage = { page: 12, chunk_id: 'chunk-12', text: '本次实际返回的第十二页片段',
  reader_url: `${root}/content?chunk_id=chunk-12`, source_url: `${root}/content?chunk_id=chunk-12`,
  retrieval_notice: '有限相关片段检索，不代表全文排除。' }
const receipt = { document_id: documentId, content_sha256: 'd'.repeat(64), title: '已批准的业务名单.pdf', status: 'loaded', passages: [passage] }

describe('actual rule data receipts', () => {
  it('groups duplicate document receipts, exposes actual pages and reuses the authenticated knowledge source', () => {
    render(<RuleDataSources finding={{ ...base, data_dependency_receipts: [receipt, { ...receipt, passages: [passage,
      { ...passage, page: 15, chunk_id: 'chunk-15', text: '另一个实际页片段', reader_url: `${root}/content?chunk_id=chunk-15` }] }] }} />)
    expect(screen.getAllByText(/已批准的业务名单.pdf · 本次检索到/)).toHaveLength(1)
    expect(screen.getByText(/本次检索到 · 第 12 页、第 15 页/)).toBeTruthy()
    expect(screen.queryByText('d'.repeat(64))).toBeNull()
    fireEvent.click(screen.getByText(/已批准的业务名单.pdf · 本次检索到/))
    expect(screen.getByText(documentId)).toBeTruthy()
    expect(screen.getByTitle(receipt.content_sha256).textContent).toContain('d'.repeat(12))
    expect(screen.getAllByText(passage.text)).toHaveLength(1)
    const actions = screen.getAllByRole('button', { name: '查看原文' })
    expect(actions).toHaveLength(2)
    fireEvent.click(actions[1])
    const dialog = screen.getByRole('dialog')
    const source = JSON.parse(within(dialog).getByText(/"document_id"/).textContent || '{}')
    expect(source).toMatchObject({ document_id: documentId, document_name: receipt.title, page: 15,
      reader_url: `${root}/content?chunk_id=chunk-15`, source_url: `${root}/source` })
    fireEvent.click(screen.getByRole('button', { name: '关闭来源' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it.each([
    { ...receipt, status: 'unavailable', reason: '指定资料版本未取得', passages: [passage] },
    { ...receipt, passages: [] },
    { ...receipt, passages: [{ ...passage, text: '  ' }] },
  ])('never claims usage or renders source actions for unavailable/empty receipts', item => {
    render(<RuleDataSources finding={{ ...base, data_dependency_receipts: [item] }} />)
    expect(screen.getByText(/本次未取得依据/)).toBeTruthy()
    expect(screen.queryByText(/本次检索到/)).toBeNull()
    fireEvent.click(screen.getByText(/本次未取得依据/))
    expect(screen.queryByRole('button', { name: '查看原文' })).toBeNull()
    expect(screen.queryByText(passage.text)).toBeNull()
  })

  it('uses nested C1 receipts while preserving an unknown page rather than inventing one', () => {
    render(<RuleDataSources finding={{ ...base, c1_review: { status: 'needs_review', data_dependency_receipts: [
      { ...receipt, passages: [{ text: '实际片段但未记录页码' }] }] } }} />)
    expect(screen.getByText(/本次检索到 · 页码未提供/)).toBeTruthy()
    fireEvent.click(screen.getByText(/本次检索到 · 页码未提供/))
    expect(screen.getByText('实际片段但未记录页码')).toBeTruthy()
    expect(screen.getByText('· 原文地址未提供')).toBeTruthy()
    expect(screen.queryByRole('button', { name: '查看原文' })).toBeNull()
  })

  it('does not use configured dependencies as proof for a historical result without receipts', () => {
    const { container } = render(<RuleDataSources finding={{ ...base, rule_revision: { rule_id: 'R1', version: 1,
      description: '规则说明', ai_prompt: '规则提示', data_dependencies: [receipt] } }} />)
    expect(container.textContent).toBe('')
  })

  it('does not rewrite another source scope into a public library original', () => {
    render(<RuleDataSources finding={{ ...base, data_dependency_receipts: [{ ...receipt, passages: [{ ...passage,
      reader_url: '/api/assistant/v1/rag/documents/personal-doc/content',
      source_url: '/api/assistant/v1/rag/documents/personal-doc/content' }] }] }} />)
    fireEvent.click(screen.getByText(/本次检索到/))
    expect(screen.queryByRole('button', { name: '查看原文' })).toBeNull()
    expect(screen.getByText('· 原文地址未提供')).toBeTruthy()
  })

  it('opens an actual personal receipt through its own authenticated locator', () => {
    const personalRoot = `/api/assistant/v1/rag/documents/${documentId}`
    render(<RuleDataSources finding={{ ...base, data_dependency_receipts: [{ ...receipt,
      library: 'personal', owner_id: 1, title: '本人资料.md', passages: [{ ...passage,
        reader_url: `${personalRoot}/content?chunk_id=chunk-12`, source_url: `${personalRoot}/source` }] }] }} />)
    fireEvent.click(screen.getByText(/本人资料.md · 本次检索到/))
    expect(screen.getByText('个人资料')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '查看原文' }))
    const source = JSON.parse(within(screen.getByRole('dialog')).getByText(/"document_id"/).textContent || '{}')
    expect(source).toMatchObject({ document_id: documentId,
      reader_url: `${personalRoot}/content?chunk_id=chunk-12`, source_url: `${personalRoot}/source` })
  })

  it('keeps the same UUID and version separate across libraries and personal owners', () => {
    const personal = { ...receipt, library: 'personal', owner_id: 1, title: '本人资料.md',
      passages: [{ ...passage, text: '本人取得的片段',
        reader_url: `/api/assistant/v1/rag/documents/${documentId}/content`,
        source_url: `/api/assistant/v1/rag/documents/${documentId}/source` }] }
    render(<RuleDataSources finding={{ ...base, data_dependency_receipts: [receipt, personal,
      { ...personal, owner_id: 2, title: '历史另一持有人资料.md', passages: [] }] }} />)
    expect(screen.getAllByText(/· 本次检索到/)).toHaveLength(2)
    expect(screen.getByText(/历史另一持有人资料.md · 本次未取得依据/)).toBeTruthy()
    fireEvent.click(screen.getByText(/本人资料.md · 本次检索到/))
    const personalDetails = screen.getByText('本人取得的片段').closest('details')!
    expect(personalDetails.textContent).not.toContain(passage.text)
    expect(within(personalDetails).getByText('个人资料')).toBeTruthy()
    fireEvent.click(within(personalDetails).getByRole('button', { name: '查看原文' }))
    expect(screen.getByRole('dialog').textContent).toContain(`/rag/documents/${documentId}/source`)
  })
})
