import { useEffect, useState } from 'react'
import { authStorageKey } from '@/deployment'
import { randomId } from '@/utils'
import type { RagAnswer, RagScope } from './ragApi'

interface KnowledgeRecord { id: string; at: string; scope: RagScope; result: RagAnswer }
interface Snapshot { key: string | null; records: KnowledgeRecord[] }

// JWT subject only namespaces local records; server permissions remain authoritative.
function historyKey(token: string, context: string): string | null {
  try {
    const encoded = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')
    const bytes = Uint8Array.from(atob(encoded.padEnd(Math.ceil(encoded.length / 4) * 4, '=')), char => char.charCodeAt(0))
    const { sub } = JSON.parse(new TextDecoder().decode(bytes)) as { sub?: string }
    return typeof sub === 'string' && sub ? `${authStorageKey('assistant-knowledge-history')}:${encodeURIComponent(sub)}:${context}` : null
  } catch { return null }
}

function read(key: string | null): Snapshot {
  if (!key) return { key, records: [] }
  try {
    const stored: unknown = JSON.parse(sessionStorage.getItem(key) || '[]')
    const records = Array.isArray(stored) ? stored.filter((item): item is KnowledgeRecord => Boolean(
      item && typeof item.id === 'string' && typeof item.at === 'string'
      && ['business_rules', 'project_design', 'law'].includes(item.scope)
      && typeof item.result?.query === 'string' && typeof item.result?.answer === 'string' && Array.isArray(item.result?.sources),
    )) : []
    return { key, records }
  } catch { return { key, records: [] } }
}

export function useKnowledgeHistory(token: string, context: string) {
  const key = historyKey(token, context)
  const [snapshot, setSnapshot] = useState<Snapshot>(() => read(key))
  const [storageError, setStorageError] = useState('')

  useEffect(() => { setSnapshot(read(key)); setStorageError('') }, [key])
  useEffect(() => {
    if (!key || snapshot.key !== key) return
    try {
      sessionStorage.setItem(key, JSON.stringify(snapshot.records))
      setStorageError('')
    } catch { setStorageError('浏览器未能保存查询记录；当前仍可查看，刷新后可能丢失。') }
  }, [key, snapshot])

  return {
    records: snapshot.key === key ? snapshot.records : [],
    storageNotice: storageError || (!key ? '当前查询仅在页面内显示，刷新后不保留。' : ''),
    add(result: RagAnswer, scope: RagScope) {
      const record = { id: randomId(), at: new Date().toISOString(), scope, result }
      setSnapshot(previous => ({ key, records: [...(previous.key === key ? previous.records : []), record] }))
    },
    clear() { setSnapshot({ key, records: [] }) },
  }
}
