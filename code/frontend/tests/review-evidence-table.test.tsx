import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import ReviewEvidenceTable from '@/views/task-object/ReviewEvidenceTable'
import { reviewEvidenceRows } from '@/views/task-object/reviewEvidence'

vi.mock('@/assistant/KnowledgeLibrary', () => ({ KnowledgeSource: ({ source }: any) =>
  <div role="dialog">{JSON.stringify(source)}</div> }))

const ref = { text: '本次实际引用原文', page: 12, verification_status: 'verified', source_kind: 'external_excerpt' }
const id = '7e27ef56-1b3c-4a6f-9e20-b00a2619b2cc'
it('shows RAG and law labels only for actual matched receipts, preserving original material links', () => {
  const onLocate = vi.fn()
  const rows = reviewEvidenceRows([
    { ...ref, retrieval_source: { tool_name: 'rag_search', scope: 'business_rules', document_id: id,
      document: '本次知识库资料', page: 12, reader_url: `/api/v1/documents/${id}/content?chunk_id=chunk-12`,
      source_url: `/api/v1/documents/${id}/source` } },
    { ...ref, retrieval_source: { tool_name: 'pkulaw-law-search_get_article', source_type: 'pkulaw',
      document: '本次查询的法规', source_url: 'https://www.pkulaw.com/chl/example.html' } },
    { text: '普通材料', doc_code: 'PI', page: 2, pdf_file: 'uploads/original.pdf' },
  ])
  render(<ReviewEvidenceTable rows={rows} onLocate={onLocate} />)
  expect(screen.getByText('知识库 RAG')).toBeTruthy()
  expect(screen.getByText('本次知识库资料 · 第 12 页')).toBeTruthy()
  expect(screen.getByText('北大法宝')).toBeTruthy()
  expect(screen.getByRole('link', { name: '查看原文' }).getAttribute('href')).toBe('https://www.pkulaw.com/chl/example.html')
  const ordinary = screen.getByText('普通材料').closest('tr')!
  expect(within(ordinary).queryByText(/知识库|北大法宝/)).toBeNull()
  fireEvent.click(within(ordinary).getByRole('button', { name: '查看原文' }))
  expect(onLocate).toHaveBeenCalledWith(expect.objectContaining({ pdf_file: 'uploads/original.pdf', page: 2 }))
  fireEvent.click(screen.getAllByRole('button', { name: '查看原文' })[0])
  expect(screen.getByRole('dialog').textContent).toContain(`/api/assistant/v1/rag/library/documents/${id}/content?chunk_id=chunk-12`)
})
it('does not invent a retrieval section for ordinary evidence or trust an unverified source claim', () => {
  render(<ReviewEvidenceTable rows={reviewEvidenceRows([{ text: '普通字段比较' },
    { ...ref, verification_status: 'unverified', retrieval_source: { tool_name: 'rag_search' } }])} />)
  expect(screen.queryByText(/知识库 RAG|北大法宝|外部来源/)).toBeNull()
  expect(screen.queryByRole('link')).toBeNull()
})
it.each(['', 'library/'])('opens a matched %s proxy receipt at its saved page without changing namespace', namespace => {
  const root = `/api/assistant/v1/rag/${namespace}documents/${id}`
  render(<ReviewEvidenceTable rows={reviewEvidenceRows([
    { ...ref, page: 4, retrieval_source: { tool_name: 'rag_search', scope: 'business_rules', document_id: id,
      document: '实际引用名单', page: 4, chunk_id: 'chunk-4',
      reader_url: `${root}/content?chunk_id=chunk-4`, source_url: `${root}/source` } },
  ])} />)
  fireEvent.click(screen.getByRole('button', { name: '查看原文' }))
  expect(JSON.parse(screen.getByRole('dialog').textContent!)).toEqual({ document_id: id,
    document_name: '实际引用名单', page: 4, chunk_id: 'chunk-4',
    reader_url: `${root}/content?chunk_id=chunk-4`, source_url: `${root}/source` })
})
it('rejects mismatched document identities, mixed namespaces and a non-law link as 北大法宝', () => {
  render(<ReviewEvidenceTable rows={reviewEvidenceRows([
    { ...ref, retrieval_source: { tool_name: 'rag_search', scope: 'business_rules', document_id: id,
      reader_url: '/api/assistant/v1/rag/documents/another-document/content',
      source_url: '/api/assistant/v1/rag/documents/another-document/source' } },
    { ...ref, retrieval_source: { tool_name: 'rag_search', scope: 'business_rules', document_id: id,
      reader_url: `/api/assistant/v1/rag/documents/${id}/content`,
      source_url: `/api/assistant/v1/rag/library/documents/${id}/source` } },
    { ...ref, verification_status: 'unverified', retrieval_source: { tool_name: 'rag_search', scope: 'business_rules', document_id: id,
      reader_url: `/api/assistant/v1/rag/documents/${id}/content`, source_url: `/api/assistant/v1/rag/documents/${id}/source` } },
    { ...ref, retrieval_source: { source_type: 'pkulaw', source_url: 'javascript:alert(1)' } },
  ])} />)
  expect(screen.queryByRole('button', { name: '查看原文' })).toBeNull()
  expect(screen.queryByRole('link')).toBeNull()
})
