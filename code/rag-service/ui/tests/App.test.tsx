import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import App from '../src/App'
import QualityReview from '../src/QualityReview'
import * as api from '../src/api'
import type { Result } from '../src/api'
vi.mock('../src/api', async importOriginal => ({ ...(await importOriginal<typeof api>()), getCapabilities: vi.fn(), answer: vi.fn(), retrieve: vi.fn(), getContent: vi.fn(), getDocuments: vi.fn(), withdrawDocument: vi.fn(), getQuality: vi.fn(), reviewQuality: vi.fn(), recheckQuality: vi.fn() }))
vi.mock('../src/OcrPdfPage', () => ({ default: ({ page }: { page: { text: string } }) => <pre>{page.text}</pre> }))
const caps = { workbench_contract_version: 1, agentic_orchestration: true, engine: 'postgres', retrieval: true, answer_generation: true, enhanced_retrieval: true, external_law_mcp: true, document_ingestion: true, supported_scopes: ['law', 'business_rules', 'project_design'], max_upload_bytes: 1000, supported_file_extensions: ['.txt'] }
const result = (name: string): Result => ({ query: name, answer: `${name}须核对[1]。`, sources: [{ citation: 1, document_id: name, document_name: name, content: `${name}原文<script>bad()</script>`, source_url: 'javascript:bad()', metadata: {} }], warnings: [], missing: [], source_status: { knowledge_base: 'ok' }, rerank_status: 'disabled', legal_applicability: { status: 'reference_only' }, retrieval_rounds: 1, stop_reason: 'sufficient', grounding: 'cited' })
beforeEach(() => { vi.mocked(api.getCapabilities).mockResolvedValue(caps); vi.mocked(api.answer).mockReset(); vi.mocked(api.retrieve).mockReset() })
function button(text: string, root: ParentNode = document) {
  return Array.from(root.querySelectorAll('button')).find(node => node.textContent?.trim() === text) as HTMLButtonElement | undefined
}
async function openLibrary(root: HTMLElement) {
  fireEvent.click(button('资料入库', root)!)
  return await waitFor(() => {
    const drawer = document.querySelector('.ant-drawer-open')
    expect(drawer).not.toBeNull()
    return drawer as HTMLElement
  })
}

it('requires confirmation before withdrawal and updates the document status', async () => {
  const doc = { id: '11111111-1111-1111-1111-111111111111', name: '待撤回资料.txt', scope: 'business_rules' as const, state: 'ready', sha256: 'a'.repeat(64) }
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [doc] })
  vi.mocked(api.withdrawDocument).mockImplementation(async () => {
    const withdrawn = { ...doc, state: 'withdrawn', stage: 'withdrawn' }
    vi.mocked(api.getDocuments).mockResolvedValue({ documents: [withdrawn] })
    return { document: withdrawn }
  })
  const { container } = render(<App />)
  await waitFor(() => expect(document.body.textContent).toContain('服务接口可访问'))
  fireEvent.click(button('资料入库')!)
  await waitFor(() => expect(document.querySelector('.ant-drawer-open')).not.toBeNull())
  const library = document.querySelector('.ant-drawer-open')!
  fireEvent.click(button('撤回资料', library)!)
  expect(api.withdrawDocument).not.toHaveBeenCalled()
  await waitFor(() => expect(document.querySelector('.ant-popover')).not.toBeNull())
  fireEvent.click(button('确认撤回', document.querySelector('.ant-popover')!)!)
  await waitFor(() => expect(document.body.textContent).toContain('待撤回资料.txt：已撤回'))
  expect(vi.mocked(api.withdrawDocument).mock.calls[0][0]).toEqual(doc)
  await waitFor(() => expect(button('撤回资料', document.querySelector('.ant-drawer-open')!)).toBeUndefined())
  expect(container.querySelector('.app')).not.toBeNull()
})

const pending = { id: '11111111-1111-1111-1111-111111111111', name: '合成待复核.txt', scope: 'law' as const, state: 'quality_review', sha256: 'a'.repeat(64), source_available: true,
  quality: { status: 'quality_review', policy_version: 'document-quality-v1', unit_count: 2, blockers: [], review_reasons: ['ocr_requires_source_comparison'], parsed_sha256: 'b'.repeat(64), report_sha256: 'c'.repeat(64) } }
const qualityData = { document: pending, pages: [{ page: 1, text: '5000 USD 不得更改。', extraction: { method: 'vision_ocr' } }, { page: 2, text: '请核对日期。', extraction: { method: 'vision_ocr' } }] }
async function openReview() {
  vi.mocked(api.getQuality).mockResolvedValue(qualityData)
  vi.mocked(api.reviewQuality).mockReset()
  const onChanged = vi.fn()
  const view = render(<QualityReview document={pending} onChanged={onChanged} />)
  await waitFor(() => expect(view.container.textContent).toContain('5000 USD 不得更改。'))
  return { review: within(view.container), onChanged }
}
async function confirmPopover(text: string) {
  let button: HTMLButtonElement | undefined
  await waitFor(() => {
    const popover = document.querySelector('.ant-popover')
    button = Array.from(popover?.querySelectorAll('button') || []).find(node => node.textContent?.trim() === text) as HTMLButtonElement | undefined
    expect(button).toBeTruthy()
  })
  fireEvent.click(button!)
}
it('requires every unit and explicit confirmation, then follows queued ingestion', async () => {
  const { review, onChanged } = await openReview()
  expect(review.getByRole('link', { name: '打开原件对照', hidden: true }).getAttribute('href')).toContain('/source')
  const approve = review.getByRole('button', { name: '核对完成并继续入库', hidden: true }) as HTMLButtonElement
  expect(approve.disabled).toBe(true)
  fireEvent.click(review.getByLabelText('已逐页对照原件核对第 1 页')); expect(approve.disabled).toBe(true)
  fireEvent.click(review.getByRole('button', { name: '下一页' }))
  fireEvent.click(review.getByLabelText('已逐页对照原件核对第 2 页')); expect(approve.disabled).toBe(false)
  vi.mocked(api.reviewQuality).mockResolvedValue({ document: { ...pending, state: 'queued', stage: 'quality_approved' } })
  fireEvent.click(approve); expect(api.reviewQuality).not.toHaveBeenCalled()
  await confirmPopover('确认核对完成')
  await waitFor(() => expect(onChanged).toHaveBeenCalledWith({ ...pending, state: 'queued', stage: 'quality_approved' }))
  expect(vi.mocked(api.reviewQuality).mock.calls[0].slice(0, 4)).toEqual([pending, [0, 1], 'approve', 'source_compared'])
})
it('clears confirmations on conflict and requires refresh before another decision', async () => {
  vi.mocked(api.getQuality).mockResolvedValue(qualityData)
  vi.mocked(api.reviewQuality).mockReset()
  const view = render(<QualityReview document={pending} onChanged={vi.fn()} />)
  await waitFor(() => expect(view.container.textContent).toContain('5000 USD 不得更改。'))
  const review = within(view.container)
  fireEvent.click(review.getByLabelText('已逐页对照原件核对第 1 页'))
  fireEvent.click(review.getByRole('button', { name: '下一页' }))
  fireEvent.click(review.getByLabelText('已逐页对照原件核对第 2 页'))
  vi.mocked(api.reviewQuality).mockRejectedValue(new Error('文档状态或版本已变化'))
  fireEvent.click(review.getByRole('button', { name: '核对完成并继续入库', hidden: true }))
  await confirmPopover('确认核对完成')
  await waitFor(() => expect(view.container.textContent).toContain('文档状态或版本已变化'))
  expect((review.getByRole('button', { name: '核对完成并继续入库', hidden: true }) as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(review.getByRole('button', { name: '上一页' }))
  expect((review.getByLabelText('已逐页对照原件核对第 1 页') as HTMLInputElement).checked).toBe(false)
  expect(api.reviewQuality).toHaveBeenCalledTimes(1)
})
it('explains unconfigured review and never offers an unauthorized approve action', async () => {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [pending] })
  const { container } = render(<App />); await waitFor(() => expect(container.textContent).toContain('服务接口可访问'))
  const library = await openLibrary(container)
  await waitFor(() => expect(library.textContent).toContain('本工作台尚未配置解析复核操作员'))
  expect(Array.from(library.querySelectorAll('button')).some(button => button.textContent?.trim() === '查看解析与复核')).toBe(false)
})
it('shows saved OCR content with a quality warning instead of reporting ingestion failure', async () => {
  vi.mocked(api.getDocuments).mockResolvedValue({ documents: [{ ...pending, page_count: 2, chunk_count: 0,
    quality: { ...pending.quality, units: [{ index: 0, page: 1, method: 'vision_ocr', review_reasons: ['ocr_requires_source_comparison'] }] } }] })
  const { container } = render(<App />); await waitFor(() => expect(container.textContent).toContain('服务接口可访问'))
  const library = await openLibrary(container)
  await waitFor(() => expect(library.textContent).toContain('已保存 · 质量待核验 · 当前不可检索 · 0 个片段'))
  expect(library.textContent).toContain('第 1 页：本单元经过 OCR，需要与原件对照')
  expect(library.textContent).not.toContain('解析失败')
})
async function submit(text: string, root: ParentNode = document) {
  const input = await waitFor(() => {
    const value = root.querySelector('textarea:not([aria-hidden="true"])') as HTMLTextAreaElement | null
    expect(value).not.toBeNull()
    return value as HTMLTextAreaElement
  })
  fireEvent.change(input, { target: { value: text } }); fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' })
}
it('binds each message citation to its own result and renders source HTML as text', async () => {
  vi.mocked(api.answer).mockResolvedValueOnce(result('第一份')).mockResolvedValueOnce(result('第二份'))
  const { container } = render(<App />)
  await waitFor(() => expect(container.textContent).toContain('服务接口可访问'))
  await submit('第一问', container); await waitFor(() => expect(container.textContent).toContain('第一份须核对'))
  await submit('第二问', container); await waitFor(() => expect(container.textContent).toContain('第二份须核对'))
  fireEvent.click(screen.getAllByRole('button', { name: '打开引用 1' })[0])
  expect(await screen.findByTestId('source-content')).toHaveProperty('textContent', '第一份原文<script>bad()</script>')
  expect(container.querySelector('script')).toBeNull()
  expect(screen.queryByRole('link', { name: '打开外部来源' })).toBeNull()
})
it('keeps gaps visible without claiming the case passed', async () => {
  vi.mocked(api.answer).mockResolvedValue({ ...result('法规'), answer: '需要补充条件', grounding: 'insufficient', legal_applicability: { status: 'context_required' }, missing: ['缺少业务时点'] })
  const { container } = render(<App />); await waitFor(() => expect(container.textContent).toContain('服务接口可访问'))
  await submit('法规问题', container)
  await waitFor(() => expect(container.textContent).toContain('缺少业务时点'))
  expect(container.textContent).toContain('缺少本案条件')
  expect(container.textContent).not.toContain('本轮依据覆盖检查通过')
})
it('labels supplied web context without implying that the service fetched or verified it', async () => {
  const value = result('网页快照')
  value.sources[0] = { ...value.sources[0], source_url: 'https://docs.example.com/rules', reader_url: null,
    metadata: { source_type: 'web_context', captured_at: '2026-10-22T00:00:00+00:00', capture_completeness: 'selection' } }
  vi.mocked(api.answer).mockResolvedValue(value)
  render(<App />); await screen.findByText(/服务接口可访问/)
  await submit('网页说了什么')
  fireEvent.click(await screen.findByRole('button', { name: '打开引用 1' }))
  expect(await screen.findByText(/调用方提供的网页文本快照/)).toBeTruthy()
  expect(screen.getByText(/选中片段/)).toBeTruthy()
  expect(screen.getByRole('link', { name: '打开外部来源' }).getAttribute('href')).toBe('https://docs.example.com/rules')
  expect(screen.queryByRole('link', { name: '打开原始文件' })).toBeNull()
})
it('reports interruption and never substitutes a demo answer', async () => {
  vi.mocked(api.answer).mockRejectedValue(new Error('连接提前结束'))
  render(<App />); await screen.findByText(/服务接口可访问/)
  await submit('为何不一致')
  expect(await screen.findByText('连接提前结束')).toBeTruthy()
  expect(screen.queryByText(/授信额度 USD/)).toBeNull()
})
it('requires explicit case conditions and sends selected purpose to the service', async () => {
  vi.mocked(api.answer).mockResolvedValue(result('法规'))
  const { container } = render(<App />); await waitFor(() => expect(container.textContent).toContain('服务接口可访问'))
  const purpose = container.querySelector('[role="combobox"][aria-label="查询用途"]')!
  fireEvent.mouseDown(purpose)
  const option = await waitFor(() => {
    const found = Array.from(document.querySelectorAll('.ant-select-item-option')).find(node => node.textContent?.trim() === '本案法规判断')
    expect(found).toBeTruthy(); return found as HTMLElement
  })
  fireEvent.click(option)
  expect((container.querySelector('textarea') as HTMLTextAreaElement).disabled).toBe(true)
  for (const [name, value] of [['业务日期', '2024-06-01'], ['司法辖区', 'CN'], ['主体类型', 'commercial_bank'], ['业务类型', 'overseas_loan']]) {
    fireEvent.change(container.querySelector(`[aria-label="${name}"]`)!, { target: { value } })
  }
  await submit('本案法规', container)
  await waitFor(() => expect(api.answer).toHaveBeenCalled())
  expect(vi.mocked(api.answer).mock.calls[0][0]).toMatchObject({ purpose: 'case_assessment', legal_context: { business_date: '2024-06-01', jurisdiction: 'CN' } })
})
it('calls evidence-only mode without answer generation', async () => {
  vi.mocked(api.retrieve).mockResolvedValue({ ...result('证据'), answer: undefined, grounding: undefined, evidence_status: 'insufficient', missing: ['缺少完整附件'] })
  render(<App />); await screen.findByText(/服务接口可访问/)
  fireEvent.mouseDown(screen.getByRole('combobox', { name: '查询模式' })); fireEvent.click(await screen.findByTitle('增强检索（仅原文）'))
  await submit('只查证据')
  expect(await screen.findByText('缺少完整附件')).toBeTruthy()
  expect(api.retrieve).toHaveBeenCalled(); expect(api.answer).not.toHaveBeenCalled()
})
it('does not call new endpoints against an older backend contract', async () => {
  vi.mocked(api.getCapabilities).mockResolvedValue({ ...caps, workbench_contract_version: 0 })
  render(<App />)
  expect(await screen.findByText('工作台与后端接口版本不匹配，需要部署匹配版本后使用。')).toBeTruthy()
  expect((screen.getByRole('textbox', { name: '' }) as HTMLTextAreaElement).disabled).toBe(true)
  expect(api.answer).not.toHaveBeenCalled(); expect(api.retrieve).not.toHaveBeenCalled()
})
it('explains when the database is ready but the agent runtime is not', async () => {
  vi.mocked(api.getCapabilities).mockResolvedValue({ ...caps, agentic_orchestration: false, answer_generation: false, enhanced_retrieval: false })
  const { container } = render(<App />)
  expect(await screen.findByText(/当前服务未启用引用问答与增强检索/)).toBeTruthy()
  expect((container.querySelector('textarea') as HTMLTextAreaElement).disabled).toBe(true)
  const upload = Array.from(container.querySelectorAll('button')).find(node => node.textContent?.trim() === '资料入库')
  expect(upload?.disabled).toBe(false)
  expect(api.answer).not.toHaveBeenCalled(); expect(api.retrieve).not.toHaveBeenCalled()
})
it('does not show an empty document state before the successful list response arrives', async () => {
  let resolveDocuments!: (value: Awaited<ReturnType<typeof api.getDocuments>>) => void
  vi.mocked(api.getDocuments).mockReturnValue(new Promise(resolve => { resolveDocuments = resolve }) as ReturnType<typeof api.getDocuments>)
  render(<App />)
  await screen.findByText(/服务接口可访问/)
  fireEvent.click(button('资料入库')!)
  const drawer = await waitFor(() => {
    const node = document.querySelector('.ant-drawer-open')
    expect(node).not.toBeNull()
    return node as HTMLElement
  })
  expect(within(drawer).getByRole('status').textContent).toContain('正在读取文档列表')
  expect(within(drawer).queryByText('尚无可展示的文档')).toBeNull()
  resolveDocuments({ documents: [{ id: '11111111-1111-1111-1111-111111111111', name: '已入库资料.txt', scope: 'law', state: 'ready' }] })
  await within(drawer).findByText('已入库资料.txt')
  expect(within(drawer).queryByRole('status')).toBeNull()
  expect(within(drawer).queryByText('尚无可展示的文档')).toBeNull()
})
it('does not promise an original file when the parsed document says it is unavailable', async () => {
  const id = '11111111-1111-1111-1111-111111111111'
  const value = result('可读片段')
  value.sources[0] = { ...value.sources[0], document_id: id, reader_url: `/api/v1/documents/${id}/content` }
  vi.mocked(api.answer).mockResolvedValue(value)
  vi.mocked(api.getContent).mockResolvedValue({ document: { id, name: '可读片段', scope: 'law', source_available: false }, pages: [{ page: null, text: '真实解析文本' }] })
  render(<App />); await screen.findByText(/服务接口可访问/)
  await submit('查原文'); await screen.findByRole('button', { name: '打开引用 1' })
  fireEvent.click(screen.getByRole('button', { name: '打开引用 1' }))
  expect(await screen.findByText('真实解析文本')).toBeTruthy()
  expect(screen.queryByRole('link', { name: '打开原始文件' })).toBeNull()
})
