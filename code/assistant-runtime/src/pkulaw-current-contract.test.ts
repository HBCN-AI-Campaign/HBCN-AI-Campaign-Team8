import { expect, test } from 'bun:test'
import { createExternalReceipts } from './business-evidence'
import { attachPkulawReceipt, type PkulawHookEvent } from './pkulaw-evidence'

const row = { gid: 'synthetic-current', law_title: '合成法规', article_content: '合成条文 😀\n保留原样。',
  article_number: '1.0', article_label: '第一条', doc_no: '合成号', timeliness: '现行有效', effectiveness: '合成层级',
  issue_department: '合成机关', issue_date: '2026-01-01', implementation_date: '2026-01-02', library: '中央',
  citation: 'https://www.pkulaw.com/chl/synthetic-current.html' }
function run(tool: string, record: unknown) {
  const receipts = createExternalReceipts('1234567890abcdef1234567890abcdef', { task_id: 1 })
  const event: PkulawHookEvent = { tool: `pkulaw-law-search_${tool}`, sessionID: 'synthetic', id: 'call', status: 'completed',
    result: { content: [{ type: 'text', text: JSON.stringify({ result: [record] }) }] } }
  attachPkulawReceipt(receipts, event)
  return receipts
}
test('current article tool preserves exact body, citation and article identity as an excerpt', () => {
  const receipts = run('search_law_articles', row)
  expect(receipts.sources[0]).toMatchObject({ document: row.law_title, excerpt: row.article_content,
    source_url: row.citation, is_full_text: false, provider_metadata: { article_number: '1.0', article_label: '第一条' } })
  expect(receipts.lookups[0].registered_count).toBe(1)
})
test('current title-only result is recorded without pretending to have statutory text', () => {
  const receipts = run('search_laws', { ...row, title: row.law_title })
  expect(receipts.sources).toEqual([])
  expect(receipts.lookups[0]).toMatchObject({ record_count: 1, reason: 'pkulaw_no_body' })
})
test('incomplete current contract cannot register fabricated body or citation', () => {
  const receipts = run('search_law_articles', { ...row, article_content: null })
  expect(receipts.sources).toEqual([])
  expect(receipts.lookups[0].reason).toBe('pkulaw_contract_mismatch')
})
