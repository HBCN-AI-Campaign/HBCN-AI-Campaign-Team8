import { authStorageKey } from '@/deployment'

export const isParseRunId = (value: string) => /^[a-f0-9]{32}$/.test(value)

// JWT subject only partitions local recovery hints. Server authorization remains authoritative.
function storageKey(token: string): string | null {
  try {
    const encoded = token.split('.')[1]?.replace(/-/g, '+').replace(/_/g, '/')
    const subject = JSON.parse(atob(encoded ?? '')).sub
    return typeof subject === 'string' && subject
      ? `${authStorageKey('last-parse-run-id')}:${encodeURIComponent(subject)}` : null
  } catch { return null }
}

export function readParseRun(token: string): string {
  try {
    const key = storageKey(token)
    const saved = key ? localStorage.getItem(key) ?? '' : ''
    return isParseRunId(saved) ? saved : ''
  } catch { return '' }
}

export function rememberParseRun(token: string, runId: string): void {
  if (!isParseRunId(runId)) return
  try {
    const key = storageKey(token)
    if (key) localStorage.setItem(key, runId)
  } catch { /* Server-side upload records remain available if browser storage is full. */ }
}
