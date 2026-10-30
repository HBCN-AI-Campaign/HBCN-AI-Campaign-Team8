import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DashboardView from '@/views/DashboardView'
import ParsingEvidencePanel from '@/views/task-object/ParsingEvidencePanel'
import { api } from '@/api'
import { useAuthStore } from '@/stores/auth'
import type { DocumentOut } from '@/types'

vi.mock('@/api', () => ({ api: { listTasks: vi.fn(), listParseRuns: vi.fn().mockResolvedValue([]) } }))

beforeEach(() => {
  vi.mocked(api.listTasks).mockReset()
  vi.mocked(api.listParseRuns).mockResolvedValue([])
  useAuthStore.setState({ role: 'reviewer', displayName: '测试审核人' })
})

describe('待办空状态与恢复', () => {
  it('失败不显示零任务，重试成功后才显示真实空库提示', async () => {
    vi.mocked(api.listTasks).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce([])
    render(<MemoryRouter><DashboardView /></MemoryRouter>)
    await screen.findByText('任务列表加载失败')
    expect(screen.queryByText('暂无审核任务')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '重新加载' }))
    await screen.findByText('暂无审核任务')
    expect(api.listTasks).toHaveBeenCalledTimes(2)
    expect(screen.getByText('经办人提交材料后，任务会显示在这里。')).toBeTruthy()
  })

  it('筛选无结果提供清除入口，并恢复真实任务列表', async () => {
    vi.mocked(api.listTasks).mockResolvedValue([{ id: 1, task_code: '2026-0006', status: 'pending', borrower: '真实任务' }])
    render(<MemoryRouter><DashboardView /></MemoryRouter>)
    await screen.findByText('2026-0006')
    fireEvent.change(screen.getByPlaceholderText('任务编号'), { target: { value: 'no-match' } })
    fireEvent.click(screen.getByRole('button', { name: /查询/ }))
    await screen.findByText('没有符合筛选条件的任务')
    fireEvent.click(screen.getByRole('button', { name: '清除全部筛选' }))
    await screen.findByText('2026-0006')
    expect(api.listTasks).toHaveBeenCalledTimes(1)
  })
})

describe('字段筛选保留当前值和真实定位', () => {
  const documents: DocumentOut[] = [
    { id: 1, doc_code: 'PAY-1', type_code: 'PAYMENT_INSTRUCTION', pdf_file: 'uploads/pay.pdf', fields: {},
      field_decisions: { currency: { value: 'CNY', value_origin: 'code', verification_status: 'accepted',
        source: { page: 1, bbox: [0.1, 0.1, 0.2, 0.2] } } } },
    { id: 2, doc_code: 'PAY-2', type_code: 'PAYMENT_INSTRUCTION', pdf_file: 'uploads/other.pdf', fields: {},
      field_decisions: { amount: { value: '90071992547409.93', value_origin: 'ai', verification_status: 'conflict',
        reminder: '核对原件', source: null } } },
  ]

  it('筛选会展开第二份匹配材料，金额不丢精度，查看缺坐标原件不造框', async () => {
    const locate = vi.fn()
    render(<ParsingEvidencePanel documents={documents} onLocate={locate} />)
    fireEvent.click(screen.getByRole('radio', { name: /待核实/ }))
    await screen.findAllByText('90071992547409.93')
    expect(screen.queryByText('CNY')).toBeNull()
    expect(screen.getByText('显示 1 / 2 个字段')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'amount 展开' }))
    fireEvent.click(screen.getByRole('button', { name: '查看原件' }))
    expect(locate).toHaveBeenCalledWith(expect.objectContaining({ doc_code: 'PAY-2', pdf_file: 'uploads/other.pdf' }))
    expect(locate.mock.calls[0][0].bbox).toBeUndefined()
    const material = screen.getByRole('button', { name: /支付指令 PAY-2/ })
    fireEvent.click(material)
    expect(material.getAttribute('aria-expanded')).toBe('false')
    fireEvent.click(material)
    expect(material.getAttribute('aria-expanded')).toBe('true')
  })

  it('搜索材料编号和工作值，清除后恢复原始字段且不修改数据', async () => {
    const before = JSON.stringify(documents)
    render(<ParsingEvidencePanel documents={documents} onLocate={vi.fn()} />)
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索字段' }), { target: { value: 'PAY-2' } })
    await screen.findAllByText('90071992547409.93')
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索字段' }), { target: { value: 'nothing' } })
    expect(screen.getByText('没有符合条件的字段')).toBeTruthy()
    fireEvent.click(screen.getAllByRole('button', { name: '清除字段筛选' })[0])
    // 全部核对完的材料默认收成一行，点开才看得到里面的字段。
    fireEvent.click(await screen.findByRole('button', { name: /支付指令 PAY-1/ }))
    await waitFor(() => expect(screen.getByText('CNY')).toBeTruthy())
    expect(JSON.stringify(documents)).toBe(before)
  })
})

describe('核对面板：待核查置顶、已核对缩略', () => {
  const suggestion = 'an aggregate Facility amount of USD60,000,000: (1) Multiple Currency Revolving Loan Facility; '
    + '(2) Import Facilities; (3) Facility for RMB Bank Acceptance Draft Acceptance; '
    + '(4) Facility for RMB Bank Acceptance Draft Discounting'
  const documents: DocumentOut[] = [{
    id: 3, doc_code: 'FOL-1', type_code: 'FACILITY_LETTER', pdf_file: 'uploads/fol.pdf', fields: {},
    field_decisions: {
      facility: {
        value: 'Combined uncommitted revolving facilities up to an aggregate Facility amount of USD60,000,000, comprising: (1)…(4)',
        suggested_value: suggestion,
        value_origin: 'ai', verification_status: 'accepted',
        source: { page: 7, bbox: [0.1, 0.1, 0.2, 0.2] },
      },
    },
  }]

  /** 已核对完的材料默认收成一行，要先点开材料、再点开那一行，才看得到完整内容。 */
  function openMaterial(name: RegExp) {
    fireEvent.click(screen.getByRole('button', { name }))
  }

  it('材料全部核对完时默认只露一行，标「全部 N 项已核对」', async () => {
    render(<ParsingEvidencePanel documents={documents} onLocate={vi.fn()} />)
    // 一眼就能看出这份材料已经确认完：只有材料头一行，字段一个都不铺开。
    expect(await screen.findByText('全部 1 项已核对')).toBeTruthy()
    expect(screen.getByText('1 个字段全部核对完')).toBeTruthy()
    expect(screen.queryByText('facility')).toBeNull()
  })

  it('待核查的排在最上面，已核对的缩成一行沉在末尾', async () => {
    const docs: DocumentOut[] = [{
      id: 6, doc_code: 'FOL-6', type_code: 'FACILITY_LETTER', pdf_file: 'uploads/fol6.pdf', fields: {},
      field_decisions: {
        amount: { value: 'USD 60,000,000', value_origin: 'ai', verification_status: 'accepted',
          source: { page: 1, bbox: [0.1, 0.1, 0.2, 0.2] } },
        date: { value: '2026-10-12', value_origin: 'ai', verification_status: 'needs_review',
          source: { page: 1, bbox: [0.3, 0.3, 0.4, 0.4] } },
      },
    }]
    render(<ParsingEvidencePanel documents={docs} onLocate={vi.fn()} />)
    const pending = await screen.findByText('date')
    const settled = screen.getByText('amount')
    // date 待核查、排在 amount 之前；已核对的那条缩成一行，只在末尾露名字与值。
    expect(pending.compareDocumentPosition(settled) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByText('已核对 1 项（点开可看完整值、原件位置，也能直接改）')).toBeTruthy()
    expect(screen.getByText('还有 1 项待核查（共 2 个字段，已核对 1 项）')).toBeTruthy()
  })

  it('点开已核对的一行：值就在原位改，右下角只留确认，不再重复显示建议', async () => {
    const save = vi.fn()
    const { container } = render(<ParsingEvidencePanel documents={documents} onLocate={vi.fn()} onSaveField={save} />)
    openMaterial(/FOL-1/)
    // 全部折叠：没点开之前一个编辑框都没有
    expect(container.querySelectorAll('.field-row-body').length).toBe(0)
    fireEvent.click(screen.getByRole('button', { name: 'facility 展开' }))
    // 落表的框里就是落表的值；建议值不再单独显示——它和这个框说的是同一件事
    const box = await screen.findByLabelText('facility 当前值') as HTMLTextAreaElement
    expect(box.value).toContain('Combined uncommitted revolving facilities')
    expect(screen.queryByText(/^建议/)).toBeNull()
    expect(screen.queryByText(suggestion)).toBeNull()
    // AI 采信的按状态标「已识别」，没有另开弹窗的「修改」按钮
    expect(screen.getByText('已识别')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /修改/ })).toBeNull()
    // 值本身就是一个可编辑框，改了之后同一个按钮从「确认」变「保存并确认」
    fireEvent.change(box, { target: { value: 'Combined uncommitted revolving Facilities' } })
    expect(screen.getByText('待保存')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    expect(save).toHaveBeenCalledWith(documents[0], expect.objectContaining({ key: 'facility' }),
      'Combined uncommitted revolving Facilities')
  })

  it('展开后只有值框和判定说明：定位原文在框右边，确认在右下角，别的都不放', async () => {
    const docs: DocumentOut[] = [{
      id: 11, doc_code: 'FOL-11', type_code: 'FACILITY_LETTER', pdf_file: 'uploads/fol11.pdf', fields: {},
      field_decisions: {
        purpose: { value: '流动资金', value_origin: 'ai', verification_status: 'needs_review',
          source: { page: 2, bbox: [0.1, 0.1, 0.2, 0.2] } },
      },
      fields: { _parsing: { fields: { purpose: {
        reason: '用途为业务员手写补注，需核对原件', issues: ['PIXEL_VERIFICATION_REQUIRED'],
      } } } },
    }]
    const { container } = render(<ParsingEvidencePanel documents={docs} onLocate={vi.fn()} />)
    fireEvent.click(screen.getByRole('button', { name: 'purpose 展开' }))
    // ① 左边是落表的框
    const body = container.querySelector('.field-row-body') as HTMLElement
    const main = body.querySelector('.field-row-main') as HTMLElement
    expect(main.querySelector('.field-row-value-box textarea')).toBeTruthy()
    // ② 右边是一块固定大小的定位原文，不写第几页（点开了自然看到）
    const locate = main.querySelector('.field-row-locate') as HTMLElement
    expect(locate.querySelector('button')!.textContent).toBe('定位原文')
    expect(container.textContent).not.toContain('第 2 页')
    // ③ 框下面是一段判定说明；问题码不单独铺标签，理由没了才拿它兜底
    const reason = body.querySelector('.field-row-reason') as HTMLElement
    expect(reason.textContent).toBe('用途为业务员手写补注，需核对原件')
    expect(body.querySelectorAll('.ant-tag').length).toBe(0)
    expect(container.textContent).not.toContain('字段证据引用')
    // ④ 展开区就这三块，确认在右下角、不在定位原文那一栏里（antd 会在两个汉字间插空格）
    expect([...body.children].map(el => el.className)).toEqual([
      'field-row-main', 'field-row-reason', 'field-row-actions',
    ])
    const actions = body.querySelector('.field-row-actions') as HTMLElement
    expect(actions.textContent!.replace(/\s/g, '')).toBe('确认')
    expect(locate.contains(actions)).toBe(false)
  })

  it('待核查的行也是点开才展开：当前值就地改，右下角只有一个确认按钮', async () => {
    const save = vi.fn()
    const docs: DocumentOut[] = [{
      id: 7, doc_code: 'FOL-7', type_code: 'FACILITY_LETTER', pdf_file: 'uploads/fol7.pdf', fields: {},
      field_decisions: {
        purpose: { value: '流动资金', value_origin: 'ai', verification_status: 'needs_review',
          source: { page: 2, bbox: [0.1, 0.1, 0.2, 0.2] } },
      },
    }]
    const { container } = render(<ParsingEvidencePanel documents={docs} onLocate={vi.fn()} onSaveField={save} />)
    // 待核查的也不默认铺开：20 个字段全展开就是一面墙，反而看不出还剩几项没核
    expect(await screen.findByText('purpose')).toBeTruthy()
    expect(container.querySelectorAll('.field-row-body').length).toBe(0)
    fireEvent.click(screen.getByRole('button', { name: 'purpose 展开' }))
    const input = await screen.findByLabelText('purpose 当前值') as HTMLTextAreaElement
    expect(input.value).toBe('流动资金')
    fireEvent.change(input, { target: { value: '采购原材料' } })
    expect(screen.getByText('待保存')).toBeTruthy()
    screen.getByRole('button', { name: '保存并确认' })   // 右下角只留这一个操作
    expect(screen.queryByRole('button', { name: /修改/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    expect(save).toHaveBeenCalledWith(docs[0], expect.objectContaining({ key: 'purpose' }), '采购原材料')
  })

  it('行字段的当前值：框固定高度、表格全铺开在框里滚，不另挂分页器', async () => {
    const longRows = Array.from({ length: 9 }, (_, i) => ({
      facility_name: '循环贷款', borrower_name: `公司${i + 1}`, amount: '1000000', currency: 'USD',
    }))
    const docs: DocumentOut[] = [{
      id: 4, doc_code: 'FOL-2', type_code: 'FACILITY_LETTER', pdf_file: 'uploads/fol2.pdf', fields: {},
      field_decisions: {
        borrower_allocations: {
          value: longRows, value_origin: 'code', verification_status: 'needs_review',
          source: { page: 8, bbox: [0.1, 0.1, 0.2, 0.2] },
        },
      },
    }]
    const { container } = render(<ParsingEvidencePanel documents={docs} onLocate={vi.fn()} />)
    fireEvent.click(await screen.findByRole('button', { name: 'borrower_allocations 展开' }))
    // 点开后行字段是逐行编辑表：9 家都在一张表里，不截断、也不用再点一次。
    await screen.findByLabelText('borrower_allocations第1行借款人名称')
    expect((screen.getByLabelText('borrower_allocations第1行借款人名称') as HTMLInputElement).value).toBe('公司1')
    expect((screen.getByLabelText('borrower_allocations第9行借款人名称') as HTMLInputElement).value).toBe('公司9')
    // 值框是固定高度自己滚，所以表格不再分页——否则页脚会被滚出视野、点不到
    expect(container.querySelector('.ant-pagination')).toBeNull()
    expect(container.querySelector('.field-row-value-box .ant-table-wrapper')).toBeTruthy()
  })

  it('右侧状态 / 置信度 / 展开三列各自定宽占位，状态文案不超过 4 个字', async () => {
    const docs: DocumentOut[] = [{
      id: 13, doc_code: 'FOL-13', type_code: 'FACILITY_LETTER', pdf_file: 'uploads/fol13.pdf', fields: {},
      field_decisions: {
        // 没有置信度的一行：右侧列不能因此塌掉或错位
        purpose: { value: '流动资金', value_origin: 'ai', verification_status: 'accepted' },
        // 有置信度的一行
        amount: { value: '100', value_origin: 'ai', verification_status: 'needs_review',
          source: { page: 1, bbox: [0.1, 0.1, 0.2, 0.2], confidence: 0.62 } },
      },
    }]
    const { container } = render(<ParsingEvidencePanel documents={docs} onLocate={vi.fn()} />)
    await screen.findByText('purpose')
    const heads = [...container.querySelectorAll('.field-row-head')]
    expect(heads.length).toBe(2)
    for (const head of heads) {
      const kids = [...head.children]
      // 最后三块永远是「状态 / 置信度 / 展开」，宽度由 CSS 定死，所以逐行对齐
      expect((kids.at(-3) as HTMLElement).className).toBe('field-row-status')
      expect((kids.at(-2) as HTMLElement).className).toBe('field-row-source')
      expect((kids.at(-1) as HTMLElement).className).toBe('field-row-toggle')
    }
    // 没有置信度也占着这一列的位置，不是消失（消失会让同一批行对不齐）
    expect(container.querySelectorAll('.field-row-source').length).toBe(2)
    expect(screen.getByText('置信度 62%')).toBeTruthy()
    // 状态文案最多 4 个字，否则定宽的框会被撑破
    const statuses = [...container.querySelectorAll('.field-row-status .ant-tag')]
      .map(tag => tag.textContent ?? '')
    expect(statuses).toContain('已识别')
    expect(statuses).toContain('待核实')
    statuses.forEach(text => expect(text.replace(/（可改）/, '').length).toBeLessThanOrEqual(4))
  })

  it('空值也当成一个合法的值：照样能填、能保存', async () => {
    const save = vi.fn()
    const docs: DocumentOut[] = [{
      id: 8, doc_code: 'PAY-8', type_code: 'PAYMENT_INSTRUCTION', pdf_file: 'uploads/pay8.pdf', fields: {},
      field_decisions: {
        remittance_info: { value: null, suggested_value: null, value_origin: 'ai',
          verification_status: 'missing', source: null },
      },
    }]
    render(<ParsingEvidencePanel documents={docs} onLocate={vi.fn()} onSaveField={save} />)
    // 摘要写「（空）」，但点开后就是一个空白编辑框——「汇款附言为空」这种情况本身就是要落表的结果。
    expect(await screen.findByText('（空）')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'remittance_info 展开' }))
    const input = screen.getByLabelText('remittance_info 当前值') as HTMLTextAreaElement
    expect(input.value).toBe('')
    fireEvent.change(input, { target: { value: '采购货款' } })
    expect(screen.getByText('待保存')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '保存并确认' }))
    expect(save).toHaveBeenCalledWith(docs[0], expect.objectContaining({ key: 'remittance_info' }), '采购货款')
  })

  it('字段不再分页：一页铺开往下滚，最后一行也能直接看到', async () => {
    const decisions = Object.fromEntries(Array.from({ length: 15 }, (_, i) => [`f${i + 1}`, {
      value: `值${i + 1}`, value_origin: 'ai', verification_status: 'accepted',
      source: { page: 1, bbox: [0.1, 0.1, 0.2, 0.2] },
    }]))
    const docs: DocumentOut[] = [{
      id: 5, doc_code: 'FOL-3', type_code: 'FACILITY_LETTER', pdf_file: 'uploads/fol3.pdf',
      fields: {}, field_decisions: decisions,
    }]
    const { container } = render(<ParsingEvidencePanel documents={docs} onLocate={vi.fn()} />)
    openMaterial(/FOL-3/)
    await screen.findByText('f1')
    // 15 个字段一页给全：没有分页器，第 15 个也在 DOM 里（不是靠翻页才出现）。
    expect(screen.getByText('f15')).toBeTruthy()
    expect(container.querySelector('.ant-pagination')).toBeNull()
  })
})
