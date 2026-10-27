import { useState } from 'react'
import { Typography } from 'antd'

/**
 * 超长候选的显示收敛：默认只显示首行，点开看全文。
 *
 * 起因：OCR 有时把一整块内容当成**一个候选**返回（实测见过一条候选 670 字、内含 14 个 `(N)` 编号），
 * 整块铺出来复核界面就没法看了。拆分那种"清单候选"属于解析侧的数据问题；前端这里先保证可读。
 *
 * 边界：截断的**只是显示**——候选原文不被改写，解析回执、审计与导出报告里仍是全文。
 */
const MAX_PREVIEW_CHARS = 160

export function CandidateText({ text }: { text: string }) {
  const [expanded, setExpanded] = useState(false)
  if (text.length <= MAX_PREVIEW_CHARS) return <Typography.Text>{text}</Typography.Text>
  const firstLine = text.slice(0, MAX_PREVIEW_CHARS).split('\n')[0]
  return (
    <Typography.Text>
      {expanded ? text : `${firstLine}…`}
      <Typography.Link style={{ marginLeft: 6 }} onClick={() => setExpanded(!expanded)}>
        {expanded ? '收起' : `展开全文（共 ${text.length} 字）`}
      </Typography.Link>
    </Typography.Text>
  )
}