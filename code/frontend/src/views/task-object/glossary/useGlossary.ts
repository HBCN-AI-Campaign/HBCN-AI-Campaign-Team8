import { useEffect, useState } from 'react'
import { buildGlossaryIndex, fetchGlossaryTerms, STATIC_GLOSSARY, type GlossaryIndex } from './glossaryData'

/**
 * 加载术语表并构建命中索引。
 *
 * 当前数据来自前端内置静态表（fetchGlossaryTerms 内部返回 STATIC_GLOSSARY）；
 * 待「慧眼助手术语 API」接入后，只需改 fetchGlossaryTerms，本 hook 与所有消费组件无需改动。
 *
 * 为避免首帧闪烁，初始值即用静态表构建的索引，异步结果到达后再替换。
 */
let cachedIndex: GlossaryIndex | null = null

export function useGlossary(): GlossaryIndex {
  const [index, setIndex] = useState<GlossaryIndex>(() => cachedIndex ?? buildGlossaryIndex(STATIC_GLOSSARY))

  useEffect(() => {
    if (cachedIndex) return
    let alive = true
    void fetchGlossaryTerms()
      .then((terms) => {
        const built = buildGlossaryIndex(terms)
        cachedIndex = built
        if (alive) setIndex(built)
      })
      .catch(() => {
        // 拉取失败时静默回退到静态表（已作为初始值），不影响审核主流程。
      })
    return () => { alive = false }
  }, [])

  return index
}
