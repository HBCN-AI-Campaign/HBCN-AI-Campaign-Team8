import { useState } from 'react'
import { Button, Tag, Typography } from 'antd'
import type { BusinessReviewFinding } from '@/types'
import { KnowledgeSource } from '@/assistant/KnowledgeLibrary'
import { isRagLocator, type RagSource } from '@/assistant/ragApi'

type Passage = { page?: number; chunk_id?: string; text: string; retrieval_notice?: string; reader_url?: string; source_url?: string }
type Receipt = { document_id: string; library: string; owner_id: number | null; content_sha256?: string; title: string; status: string; reason?: string; passages: Passage[] }
const record = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)

function receiptsOf(finding: BusinessReviewFinding): Receipt[] {
  const raw = Array.isArray(finding.data_dependency_receipts) ? finding.data_dependency_receipts
    : finding.c1_review?.data_dependency_receipts
  if (!Array.isArray(raw)) return []
  const grouped = new Map<string, Receipt>()
  raw.filter(record).forEach((item, index) => {
    const id = typeof item.document_id === 'string' ? item.document_id : ''
    const library = typeof item.library === 'string' ? item.library : 'shared'
    const owner = library === 'personal' && typeof item.owner_id === 'number' ? item.owner_id : null
    const key = `${library}:${owner ?? ''}:${id || index}:${item.content_sha256 || ''}:${item.status || ''}`
    const receipt = grouped.get(key) || { document_id: id, library, owner_id: owner,
      content_sha256: typeof item.content_sha256 === 'string' ? item.content_sha256 : undefined,
      title: typeof item.title === 'string' && item.title.trim() ? item.title : '资料（名称未记录）',
      status: String(item.status || ''), reason: typeof item.reason === 'string' ? item.reason : undefined, passages: [] }
    if (receipt.status === 'loaded' && Array.isArray(item.passages)) item.passages.filter(record).forEach(value => {
      if (typeof value.text !== 'string' || !value.text.trim()) return
      const passage: Passage = { text: value.text,
        page: typeof value.page === 'number' && Number.isInteger(value.page) && value.page > 0 ? value.page : undefined,
        chunk_id: typeof value.chunk_id === 'string' ? value.chunk_id : undefined,
        reader_url: typeof value.reader_url === 'string' ? value.reader_url : undefined,
        source_url: typeof value.source_url === 'string' ? value.source_url : undefined,
        retrieval_notice: typeof value.retrieval_notice === 'string' ? value.retrieval_notice : undefined }
      if (!receipt.passages.some(previous => previous.page === passage.page
        && previous.chunk_id === passage.chunk_id && previous.text === passage.text)) receipt.passages.push(passage)
    })
    grouped.set(key, receipt)
  })
  return [...grouped.values()]
}

function sourceFor(receipt: Receipt, passage: Passage): RagSource | null {
  if (!['personal', 'shared'].includes(receipt.library)) return null
  const root = `/api/assistant/v1/rag/${receipt.library === 'shared' ? 'library/' : ''}documents/${encodeURIComponent(receipt.document_id)}`
  const libraryLocator = (url?: string): url is string => isRagLocator(url)
    && (url === `${root}/source` || url === `${root}/content` || url.startsWith(`${root}/content?`))
  const reader = [passage.reader_url, passage.source_url].find(url => libraryLocator(url) && /\/content(?:\?|$)/.test(url))
  const original = libraryLocator(passage.source_url) && /\/source(?:\?|$)/.test(passage.source_url)
    ? passage.source_url : reader?.replace(/\/content(?:\?.*)?$/, '/source')
  if (!reader || !original) return null
  return { document_id: receipt.document_id, document_name: receipt.title,
    page: passage.page, chunk_id: passage.chunk_id, reader_url: reader, source_url: original }
}

export default function RuleDataSources({ finding }: { finding: BusinessReviewFinding }) {
  const receipts = receiptsOf(finding)
  const [source, setSource] = useState<RagSource | null>(null)
  if (!receipts.length) return null
  return <section aria-label="本次资料依据">
    <Typography.Text strong>本次资料依据</Typography.Text> <Tag color="blue">知识库 RAG</Tag>
    {receipts.map((receipt, index) => {
      const pages = [...new Set(receipt.passages.map(passage => passage.page))]
      const loaded = receipt.status === 'loaded' && receipt.passages.length > 0
      const pageText = pages.map(page => page ? `第 ${page} 页` : '页码未提供').join('、')
      return <details key={index} className="review-finding-details">
        <summary>{receipt.title} · {loaded ? `本次检索到 · ${pageText}` : '本次未取得依据'}</summary>
        <Tag>{receipt.library === 'personal' ? '个人资料' : receipt.library === 'shared' ? '公共资料' : '资料库未记录'}</Tag>
        {receipt.document_id && <p>资料编号：<Typography.Text copyable={{ text: receipt.document_id }}>{receipt.document_id}</Typography.Text></p>}
        {receipt.content_sha256 && <p>采用版本：<Typography.Text title={receipt.content_sha256} copyable={{ text: receipt.content_sha256 }}>{receipt.content_sha256.slice(0, 12)}</Typography.Text></p>}
        {!loaded ? <p>{receipt.reason || '本次未取得可用片段，不能据此形成结论。'}</p>
          : pages.map(page => {
            const passages = receipt.passages.filter(passage => passage.page === page)
            const location = passages.map(passage => sourceFor(receipt, passage)).find(Boolean)
            const notices = [...new Set(passages.map(passage => passage.retrieval_notice).filter(Boolean))]
            return <div key={page ?? 'unknown'}>
              <Typography.Text strong>{page ? `第 ${page} 页` : '页码未提供'}</Typography.Text>
              {location ? <Button type="link" size="small" onClick={() => setSource(location)}>查看原文</Button>
                : <Typography.Text type="secondary"> · 原文地址未提供</Typography.Text>}
              {passages.map((passage, passageIndex) => <blockquote key={passageIndex} style={{ whiteSpace: 'pre-wrap' }}>{passage.text}</blockquote>)}
              {notices.map(notice => <p key={notice}>{notice}</p>)}
            </div>
          })}
      </details>
    })}
    {source && <KnowledgeSource source={source} onClose={() => setSource(null)} />}
  </section>
}
