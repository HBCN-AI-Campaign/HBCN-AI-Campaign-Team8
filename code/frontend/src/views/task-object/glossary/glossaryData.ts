/** Shared persisted glossary; unavailable data never falls back to unverified definitions. */
import { listGlossary, type GlossaryEntry } from '../../settings/glossaryApi'

export interface GlossaryTerm {
  term: string
  definition: string
  detail?: string
  aliases?: string[]
  category?: string
  entry?: GlossaryEntry
}
export const STATIC_GLOSSARY: GlossaryTerm[] = []
export function asGlossaryTerm(entry: GlossaryEntry): GlossaryTerm {
  return { term: entry.term, definition: entry.user_note || entry.plain_explanation,
    detail: entry.gap_or_caution, aliases: entry.aliases, entry }
}
export async function fetchGlossaryTerms(): Promise<GlossaryTerm[]> {
  return (await listGlossary()).terms.map(asGlossaryTerm)
}

/** 术语命中索引：别名 → 规范术语，便于在文本中快速匹配。 */
export interface GlossaryIndex {
  error?: string
  terms: GlossaryTerm[]
  /** 所有可匹配词（term + aliases），按长度降序，优先匹配更长的词，避免「提款」先于「提款申请」命中。 */
  matchers: Array<{ phrase: string; term: GlossaryTerm }>
}

export function buildGlossaryIndex(terms: GlossaryTerm[]): GlossaryIndex {
  const matchers: GlossaryIndex['matchers'] = []
  for (const term of terms) {
    const phrases = [term.term, ...(term.aliases ?? [])]
    for (const phrase of phrases) {
      if (phrase.trim()) matchers.push({ phrase: phrase.trim(), term })
    }
  }
  // A shared alias cannot silently select one of several scenario definitions.
  const owners = new Map<string, Set<string>>()
  for (const m of matchers) {
    const key = m.phrase.toLocaleLowerCase()
    const group = owners.get(key) ?? new Set<string>()
    group.add(m.term.term); owners.set(key, group)
  }
  const unambiguous = matchers.filter(m => owners.get(m.phrase.toLocaleLowerCase())?.size === 1)
  unambiguous.sort((a, b) => b.phrase.length - a.phrase.length)
  return { terms, matchers: unambiguous }
}
