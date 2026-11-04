import { App } from 'antd'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import GlossaryText from '@/views/task-object/glossary/GlossaryText'
import { buildGlossaryIndex } from '@/views/task-object/glossary/glossaryData'

// Isolated fixtures only; product reads the persistent API, never this data.
const terms = [
  { term: '提款', definition: '测试说明' },
  { term: '汇款附言', definition: '测试说明' },
]

describe('审核说明中的通用术语释义', () => {
  it('保留原审核说明、金额和编号，只给命中词增加解释入口', () => {
    const text = '合同 C-001 的提款金额 USD 1,250.00 待核对；第二笔提款仍需依据原件。'
    const view = render(<GlossaryText text={text} index={buildGlossaryIndex(terms)} />)
    expect(view.container.textContent).toBe(text)
    expect(screen.getAllByRole('button', { name: '术语：提款' })).toHaveLength(1)
  })

  it('点击词条显示通用释义，不显示未接通的 AI 入口或发起模型请求', async () => {
    const fetcher = vi.fn()
    vi.stubGlobal('fetch', fetcher)
    try {
      render(<App><GlossaryText text="请检查汇款附言。" index={buildGlossaryIndex(terms)} /></App>)
      fireEvent.click(screen.getByRole('button', { name: '术语：汇款附言' }))
      expect(await screen.findByText('通俗说明（编写）')).toBeTruthy()
      expect(document.querySelector('.glossary-pop-def')?.textContent).toBeTruthy()
      expect(screen.queryByRole('button', { name: 'AI 详解' })).toBeNull()
      expect(fetcher).not.toHaveBeenCalled()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('没有词条命中或没有说明时不增加多余内容', () => {
    const index = buildGlossaryIndex(terms)
    const view = render(<GlossaryText text="原文编号 X-2048" index={index} />)
    expect(view.container.textContent).toBe('原文编号 X-2048')
    expect(screen.queryByRole('button')).toBeNull()
    view.rerender(<GlossaryText text={null} index={index} />)
    expect(view.container.textContent).toBe('')
  })
  it('英文别名忽略大小写并要求整词，键盘可以展开', async () => {
    const view = render(<GlossaryText text="xSOFRy SOFR sofr" index={buildGlossaryIndex([{ term: '参考利率', definition: '测试', aliases: ['sofr'] }])} />)
    expect(view.container.textContent).toBe('xSOFRy SOFR sofr')
    expect(screen.getAllByRole('button', { name: '术语：参考利率' })).toHaveLength(1)
    fireEvent.keyDown(screen.getByRole('button', { name: '术语：参考利率' }), { key: 'Enter' })
    expect(await screen.findByText('通俗说明（编写）')).toBeTruthy()
  })
})
