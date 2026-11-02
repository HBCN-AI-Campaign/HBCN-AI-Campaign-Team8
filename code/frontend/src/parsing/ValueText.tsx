import { useLayoutEffect, useRef, useState } from 'react'
import { Typography } from 'antd'

/**
 * 识别值统一展示口径（七种单据共用一套，不按单据类型分叉）：
 *
 *   - 值本身**不折叠、不截断**，超高了在格子里就地滚；
 *   - 限高 240px ≈ 10 行（表格 22px/行）。取值依据是授信函的实测分布：
 *     授信段明细 6 行 ≈210px、逐授信条款 4 条 ≈140px 要能整段看到，不让业务员先滚一下；
 *     借款人授信分配 57 行 ≈1500px、借款人整句 ≈1280px、提款方式 ≈640px 这类四五屏长的，
 *     在格子里滚。18 个字段里 12 个完全不受影响。
 *   - 溢出时在下方标一行「共 N 行/字，窗口内可滚动」，让人知道下面还有内容（不是被截掉了）。
 *
 * 换阈值只改这一个常量，三个入口（创建任务页、识别核对、解析结果页）同时生效。
 */
export const MAX_VALUE_HEIGHT = 240

export function ValueText({ text, strong }: { text: string; strong?: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  const [overflow, setOverflow] = useState(false)
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    setOverflow(el.scrollHeight > el.clientHeight + 2)
  }, [text])
  const lines = text.split('\n').length
  return (
    <div>
      <div
        ref={box}
        data-value-box=""
        style={{
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
          maxHeight: MAX_VALUE_HEIGHT,
          overflow: 'auto',
          scrollbarWidth: 'thin',
          paddingRight: 4,
        }}
      >
        <Typography.Text strong={strong}>{text}</Typography.Text>
      </div>
      {overflow && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {lines > 1 ? `共 ${lines} 行` : `共 ${text.length} 字`}，窗口内可滚动
        </Typography.Text>
      )}
    </div>
  )
}
