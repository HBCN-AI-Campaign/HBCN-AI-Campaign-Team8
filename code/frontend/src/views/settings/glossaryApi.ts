import { http } from '@/api'

export interface GlossarySource {
  id: string; title: string; publisher: string; version: string; status: string
  scope: string; url: string; note: string; locator: string
}
export interface GlossaryEntry {
  id: string; term: string; revision: number; aliases: string[]; user_note: string
  plain_explanation: string; source_definition: string; authority: boolean
  status: string; scope: string; locator: string; version_status: string
  hsbc_mapping: string; gap_or_caution: string; sources: GlossarySource[]; research_version: string
}
export interface GlossaryHistory {
  revision: number; before: GlossaryEntry | null; after: GlossaryEntry
  actor_name: string; reason: string; created_at: string
}
export const GLOSSARY_CHANGED = 'glossary-changed'
export async function listGlossary(q = '') {
  const { data } = await http.get<{ contract_version: string; terms: GlossaryEntry[]; can_edit: boolean }>('/api/glossary', { params: { q } })
  if (data.contract_version !== 'glossary-v1' || !Array.isArray(data.terms)) throw new Error('术语接口版本不匹配')
  return data
}
export async function saveGlossary(entry: GlossaryEntry, user_note: string, aliases: string[]) {
  const { data } = await http.put<GlossaryEntry>(`/api/glossary/${encodeURIComponent(entry.id)}`, { revision: entry.revision, user_note, aliases })
  window.dispatchEvent(new Event(GLOSSARY_CHANGED))
  return data
}
export async function glossaryHistory(id: string) {
  return (await http.get<GlossaryHistory[]>(`/api/glossary/${encodeURIComponent(id)}/history`)).data
}
export function citationUrl(url: string) {
  try { const parsed = new URL(url); return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : undefined } catch { return undefined }
}
