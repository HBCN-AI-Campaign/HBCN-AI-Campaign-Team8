import { useState } from 'react'
import { Button, Table, Tag, Typography } from 'antd'
import type { FieldSource } from '@/types'
import { KnowledgeSource } from '@/assistant/KnowledgeLibrary'
import { isRagLocator, type RagSource } from '@/assistant/ragApi'
import { reviewEvidenceRows, validReviewLocation } from './reviewEvidence'
import { typeLabel } from '@/utils'

type Row = ReturnType<typeof reviewEvidenceRows>[number]
const string = (value: unknown): string | undefined => typeof value === 'string' && value ? value : undefined

function ragSource(receipt: NonNullable<Row['retrieval']>): RagSource | null {
  if (receipt.tool_name !== 'rag_search' || receipt.scope !== 'business_rules') return null
  const documentId = string(receipt.document_id)
  if (!documentId || !/^[a-zA-Z0-9_-]+$/.test(documentId)) return null
  // Keep the receipt's personal/shared namespace and exact document identity.
  // Legacy raw service links still use the existing shared proxy.
  const locator = (value: unknown) => {
    const url = string(value)
    if (!url) return undefined
    if (isRagLocator(url) && ['', 'library/'].some(namespace =>
      url.startsWith(`/api/assistant/v1/rag/${namespace}documents/${documentId}/`))) return url
    const root = `/api/v1/documents/${documentId}/`
    if (!url.startsWith(root)) return undefined
    const path = url.replace('/api/v1/documents/', '/api/assistant/v1/rag/library/documents/')
    return isRagLocator(path) ? path : undefined
  }
  const reader = locator(receipt.reader_url)
  const original = locator(receipt.source_url)
  if (!reader || !original || reader.split('/content')[0] !== original.split('/source')[0]) return null
  return { document_id: documentId, document_name: string(receipt.document),
    page: typeof receipt.page === 'number' ? receipt.page : undefined,
    chunk_id: string(receipt.chunk_id), reader_url: reader, source_url: original }
}

function externalUrl(receipt: NonNullable<Row['retrieval']>): string | undefined {
  const value = string(receipt.source_url) || string(receipt.reader_url)
  if (!value) return undefined
  try {
    const url = new URL(value)
    if (url.protocol !== 'https:' || url.username || url.password) return undefined
    if (receipt.source_type === 'pkulaw' && !(url.hostname === 'pkulaw.com' || url.hostname.endsWith('.pkulaw.com'))) return undefined
    return url.href
  } catch { return undefined }
}

export default function ReviewEvidenceTable({ rows, onLocate }: { rows: Row[]; onLocate?: (source: FieldSource) => void }) {
  const [source, setSource] = useState<RagSource | null>(null)
  return <>
    <Table className="review-evidence-table" size="small" pagination={false}
      dataSource={rows.map((row, index) => ({ ...row, key: index }))}
      columns={[
        { title: '比较依据', render: (_, row: Row) => {
          const receipt = row.retrieval
          const label = receipt?.tool_name === 'rag_search' ? '知识库 RAG'
            : receipt?.source_type === 'pkulaw' ? '北大法宝' : receipt ? '外部来源' : null
          const code = row.source?.doc_code
          const material = code?.replace(/^(.*)-(\d+)$/, (_, type, number) => `${typeLabel(type)} ${number}`)
          return <>{!receipt && material && <div><Typography.Text type="secondary">{material}
            {typeof row.source?.page === 'number' && row.source.page > 0 ? ` · 第 ${row.source.page} 页` : ''}</Typography.Text></div>}
          {label && <div style={{ marginBottom: 4 }}>
            <Tag color={receipt?.source_type === 'pkulaw' ? 'purple' : 'blue'}>{label}</Tag>
            <Typography.Text type="secondary">{string(receipt?.document)}
              {typeof receipt?.page === 'number' && receipt.page > 0 ? ` · 第 ${receipt.page} 页` : ''}</Typography.Text>
          </div>}<span className="review-evidence-quote">{row.text}</span></>
        } },
        { title: '看原文', width: 110, render: (_, row: Row) => {
          if (row.source?.pdf_file) return <Button type="link" size="small"
            title={validReviewLocation(row.source) ? `第 ${row.source.page} 页` : '可打开原件，当前引用无法框定位'}
            onClick={() => onLocate?.(row.source!)}>查看原文</Button>
          if (row.retrieval) {
            const rag = ragSource(row.retrieval)
            if (rag) return <Button type="link" size="small" onClick={() => setSource(rag)}>查看原文</Button>
            const url = externalUrl(row.retrieval)
            if (url) return <a href={url} target="_blank" rel="noopener noreferrer">查看原文</a>
            return <Typography.Text type="secondary">仅有引文</Typography.Text>
          }
          return <Typography.Text type="secondary">无法定位</Typography.Text>
        } },
      ]} />
    {source && <KnowledgeSource source={source} onClose={() => setSource(null)} />}
  </>
}
