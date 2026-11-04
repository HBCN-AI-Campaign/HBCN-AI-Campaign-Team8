import { useEffect, useState } from 'react'
import { buildGlossaryIndex, fetchGlossaryTerms, type GlossaryIndex } from './glossaryData'
import { GLOSSARY_CHANGED } from '../../settings/glossaryApi'

/** Shared persisted data; refresh after saves, no static/cross-user fallback. */
export function useGlossary(): GlossaryIndex {
  const [index, setIndex] = useState<GlossaryIndex>(() => buildGlossaryIndex([]))
  useEffect(() => {
    let alive = true
    let generation = 0
    const load = () => {
      const request = ++generation
      void fetchGlossaryTerms().then(terms => {
        if (alive && request === generation) setIndex(buildGlossaryIndex(terms))
      }).catch(() => {
        if (alive && request === generation) setIndex({ ...buildGlossaryIndex([]), error: '术语暂不可用' })
      })
    }
    load()
    window.addEventListener(GLOSSARY_CHANGED, load)
    window.addEventListener('focus', load)
    return () => { alive = false; window.removeEventListener(GLOSSARY_CHANGED, load); window.removeEventListener('focus', load) }
  }, [])
  return index
}
