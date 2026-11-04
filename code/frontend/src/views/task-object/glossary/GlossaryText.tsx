import { Fragment, useMemo } from 'react'
import { Popover, Typography } from 'antd'
import { BookOutlined } from '@ant-design/icons'
import type { GlossaryIndex, GlossaryTerm } from './glossaryData'
import './glossary.css'
import { citationUrl } from '../../settings/glossaryApi'

/**
 * 术语气泡解释内容：定义 + 补充说明 + 预留「AI 详解」入口。
 */
function TermPopoverContent({ term }: { term: GlossaryTerm }) {
  return (
    <div className="glossary-pop">
      <div className="glossary-pop-term">
        <BookOutlined /> {term.term}
        {term.category && <span className="glossary-pop-cat">{term.category}</span>}
      </div>
      <Typography.Text type="secondary">{term.entry?.user_note ? '用户说明' : '通俗说明（编写）'}</Typography.Text>
      <Typography.Paragraph className="glossary-pop-def">{term.definition}</Typography.Paragraph>
      {term.detail && <Typography.Paragraph type="secondary" className="glossary-pop-detail">{term.detail}</Typography.Paragraph>}
      {term.entry && <>
        <Typography.Text type="secondary">{term.entry.authority ? term.entry.status : '无权威引用'} · 修订 {term.entry.revision}</Typography.Text>
        <div>适用范围：{term.entry.scope}</div>
        {term.entry.source_definition && <Typography.Paragraph style={{ whiteSpace: 'pre-wrap' }}>来源原文：{term.entry.source_definition}</Typography.Paragraph>}
        {term.entry.sources.map(s => <div key={s.id}>
          {citationUrl(s.url) ? <a href={citationUrl(s.url)} target="_blank" rel="noreferrer">{s.title}</a> : s.title}
          <div>{s.locator} · {s.version} · {s.status}</div>
        </div>)}
      </>}
      {/*
        预留：待「慧眼助手术语 API」接入后，这里放一个「AI 详解」按钮，
        点击后按当前任务上下文向慧眼助手请求针对性解释。暂不渲染，避免给出点了没反应的入口。
      */}
    </div>
  )
}

/** 命中术语的高亮片段：虚线下划线 + 可点击气泡。 */
function TermMark({ matched, term }: { matched: string; term: GlossaryTerm }) {
  return (
    <Popover
      content={<TermPopoverContent term={term} />}
      trigger={['hover', 'click']}
      placement="top"
      overlayClassName="glossary-popover"
    >
      <span className="glossary-term" tabIndex={0} role="button" aria-label={`术语：${term.term}`}
        onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); event.currentTarget.click() } }}>
        {matched}
      </span>
    </Popover>
  )
}

/**
 * 扫描纯文本，把命中的术语替换成可解释的高亮片段。
 *
 * 规则：
 * - 用 index.matchers（按长度降序）从左到右贪婪匹配，优先匹配更长的词；
 * - 同一个术语在一段文本里只高亮「首次」出现，避免满屏下划线干扰阅读（成熟产品常见做法）；
 * - 未命中的部分原样输出。
 */
function highlight(text: string, index: GlossaryIndex): React.ReactNode[] {
  const nodes: React.ReactNode[] = []
  const seen = new Set<string>()
  let i = 0
  let plainStart = 0
  let keyCounter = 0

  const flushPlain = (end: number) => {
    if (end > plainStart) nodes.push(text.slice(plainStart, end))
  }

  while (i < text.length) {
    let hit: { phrase: string; term: GlossaryTerm } | null = null
    for (const matcher of index.matchers) {
      if (seen.has(matcher.term.term)) continue
      const phrase = matcher.phrase
      const isLatin = /[a-zA-Z0-9]/.test(phrase)
      const at = text.slice(i, i + phrase.length)
      const equal = isLatin ? at.toLocaleLowerCase() === phrase.toLocaleLowerCase() : at === phrase
      const boundary = !isLatin || (!/[a-zA-Z0-9_]/.test(text[i - 1] ?? '') && !/[a-zA-Z0-9_]/.test(text[i + phrase.length] ?? ''))
      if (equal && boundary) { hit = matcher; break }
    }
    if (hit) {
      flushPlain(i)
      seen.add(hit.term.term)
      nodes.push(<TermMark key={`gm-${keyCounter++}`} matched={text.substr(i, hit.phrase.length)} term={hit.term} />)
      i += hit.phrase.length
      plainStart = i
    } else {
      i += 1
    }
  }
  flushPlain(text.length)
  return nodes
}

/**
 * 将一段文本内嵌术语高亮渲染。用于规则审核的「原因/建议」等说明性文字。
 *
 * 用法：<GlossaryText text={finding.reason} index={glossary} />
 */
export default function GlossaryText({ text, index, as = 'span', className }: {
  text: string | null | undefined
  index: GlossaryIndex
  as?: 'span' | 'div' | 'p'
  className?: string
}) {
  const content = useMemo(() => (text ? highlight(text, index) : null), [text, index])
  if (!text) return null
  const Tag = as
  return (
    <Tag className={className} title={index.error}>
      {content?.map((node, idx) => <Fragment key={idx}>{node}</Fragment>)}
    </Tag>
  )
}
