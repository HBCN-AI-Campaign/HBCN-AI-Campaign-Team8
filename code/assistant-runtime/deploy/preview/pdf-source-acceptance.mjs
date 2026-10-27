// Browser acceptance for the assistant's original-document viewer.
// Uses a disposable local account/task and synthetic citations; model runs are intercepted.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'

const require = createRequire(import.meta.url)
const { chromium } = require('playwright')
const site = process.env.HBCN_PDF_TEST_URL || 'http://127.0.0.1:5184'
assert(['127.0.0.1', 'localhost'].includes(new URL(site).hostname), 'Synthetic acceptance must stay on loopback')
const browser = await chromium.launch({ channel: process.env.HBCN_BROWSER_CHANNEL || 'msedge', headless: true })
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
const page = await context.newPage()
let runId = ''
let runRequests = 0
const errors = []
page.on('pageerror', () => errors.push('uncaught_page_error'))

try {
  await page.goto(`${site}/login`)
  await page.getByPlaceholder('用户名', { exact: true }).fill('acceptance-owner')
  await page.getByPlaceholder('密码', { exact: true }).fill('local-acceptance-only')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForURL((url) => url.pathname !== '/login')
  await page.goto(`${site}/assistant?task_code=SYNTHETIC-COLLAB-1`)
  await page.getByRole('button', { name: '发送消息' }).waitFor()

  await page.route('**/api/assistant/v1/sessions/*/runs', async (route) => {
    runRequests += 1
    runId = `synthetic-pdf-run-${runRequests}`
    const request = route.request().postDataJSON()
    await route.fulfill({ json: {
      id: runId, status: 'running', user_id: 1, session_id: Number(new URL(route.request().url()).pathname.split('/').at(-2)),
      client_message_id: request.client_message_id,
    } })
  })

  const citedMessage = {
    id: 'synthetic-pdf-answer', role: 'assistant', content: '已打开任务材料供人工核对。', status: 'completed',
    steps: [{ key: 'evidence', label: '读取授权证据', detail: '已检索 2 条合成证据', status: 'completed' }],
    citations: [
      { id: 'E1', reference_id: 'E1', source_id: 'F1', evidence_type: 'document', doc_code: 'F1', type_code: 'facility_letter',
        source: '合成授信函', label: 'F1 · 授信函', detail: '仅用于 PDF 位置验收', page: 2, bbox: [0.12, 0.42, 0.45, 0.46], pdf_file: 'facility_letter.pdf' },
      { id: 'E2', reference_id: 'E2', source_id: 'F1', evidence_type: 'document', doc_code: 'F1', type_code: 'facility_letter',
        source: '合成授信函', label: 'F1 · 授信函（无坐标）', detail: '验证不伪造高亮', page: 2, pdf_file: 'facility_letter.pdf' },
    ],
  }
  await page.route('**/api/assistant/v1/sessions/*/events**', async (route) => {
    const url = new URL(route.request().url())
    const requestedRun = url.searchParams.get('run_id')
    await route.fulfill({ json: {
      events: requestedRun === runId ? [{ id: 1, run_id: runId, event: 'message_end', message: citedMessage }] : [],
      cursor: requestedRun === runId ? 1 : 0,
      has_more: false,
      active_run: null,
    } })
  })

  await page.locator('.hy-composer textarea').fill('请打开合成材料引用')
  await page.getByRole('button', { name: '发送消息' }).click()
  await page.getByText('复制答复', { exact: true }).waitFor()
  assert.equal(runRequests, 1, 'Only one synthetic run admission is intercepted')
  await page.getByRole('button', { name: /参考依据/ }).click()

  await page.getByRole('button', { name: '查看原件：F1' }).first().click()
  const modal = page.locator('.hy-pdf-source-modal')
  await modal.waitFor()
  await modal.locator('canvas').waitFor()
  await page.waitForFunction(() => {
    const spinner = document.querySelector('.hy-pdf-source-modal .ant-spin-spinning')
    const canvas = document.querySelector('.hy-pdf-source-modal canvas')
    return !spinner && canvas instanceof HTMLCanvasElement && canvas.width > 0 && canvas.height > 0
  })
  const rendered = await modal.locator('canvas').evaluate((canvas) => {
    const element = canvas
    const pixels = element.getContext('2d').getImageData(0, 0, element.width, element.height).data
    let nonWhite = 0
    for (let index = 0; index < pixels.length; index += 64) {
      if (pixels[index] < 235 || pixels[index + 1] < 235 || pixels[index + 2] < 235) nonWhite += 1
    }
    return { width: element.width, height: element.height, nonWhite }
  })
  assert(rendered.width > 0 && rendered.height > 0 && rendered.nonWhite > 20, `Expected visible PDF ink: ${JSON.stringify(rendered)}`)
  const highlight = modal.locator('.pdf-source-highlight')
  await highlight.waitFor()
  const highlightBounds = await highlight.boundingBox()
  assert(highlightBounds && highlightBounds.width > 0 && highlightBounds.height > 0, 'A valid normalized BBox draws a highlight')
  const pageBounds = await modal.locator('canvas').boundingBox()
  assert(pageBounds && highlightBounds.x >= pageBounds.x && highlightBounds.y >= pageBounds.y
    && highlightBounds.x + highlightBounds.width <= pageBounds.x + pageBounds.width + 2
    && highlightBounds.y + highlightBounds.height <= pageBounds.y + pageBounds.height + 2,
  'Highlight must remain inside the rendered page')
  await modal.locator('.ant-modal-close').click()
  await modal.waitFor({ state: 'hidden' })

  await page.getByRole('button', { name: '查看原件：F1' }).nth(1).click()
  await modal.waitFor()
  await modal.getByRole('note').getByText('原件已打开，但没有有效的原文坐标，无法自动高亮；请按页码人工核对。').waitFor()
  assert.equal(await modal.locator('.pdf-source-highlight').count(), 0, 'Missing coordinates never fabricate a highlight')
  await modal.locator('.ant-modal-close').click()
  await modal.waitFor({ state: 'hidden' })

  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: '查看原件：F1' }).first().click()
  await modal.waitFor()
  await page.waitForTimeout(400)
  await page.waitForFunction(() => {
    const canvas = document.querySelector('.hy-pdf-source-modal canvas')
    return canvas instanceof HTMLCanvasElement && canvas.width > 0
  })
  const mobile = await modal.evaluate((element) => {
    const box = element.getBoundingClientRect()
    const content = element.querySelector('.ant-modal-content')?.getBoundingClientRect()
    const canvas = element.querySelector('canvas')?.getBoundingClientRect()
    const scroll = element.querySelector('[style*="overflow: auto"]')?.getBoundingClientRect()
    if (!content || !canvas || !scroll) throw new Error('PDF viewer bounds are unavailable')
    return { modal: { x: box.x, right: box.right }, content: { x: content.x, right: content.right }, canvas: { x: canvas.x, right: canvas.right }, scroll: { x: scroll.x, right: scroll.right } }
  })
  assert(mobile.modal.x >= 0 && mobile.modal.right <= 391, `Modal must fit mobile viewport: ${JSON.stringify(mobile)}`)
  assert(mobile.canvas.x >= mobile.scroll.x && mobile.canvas.right <= mobile.scroll.right,
    `PDF canvas must fit the mobile reading area: ${JSON.stringify(mobile)}`)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'No mobile page overflow')
  assert.equal(errors.length, 0, 'No uncaught browser errors')
  console.log(JSON.stringify({ passed: true, checks: ['real_sample_pdf_rendered', 'valid_bbox_highlighted', 'missing_bbox_warned', 'mobile_viewer_fits'],
    model_called: false, intercepted_runs: runRequests, browser_errors: errors.length }))
} catch (error) {
  console.error(JSON.stringify({ passed: false, error: error?.name || 'Error', detail: error?.message?.slice(0, 1200) }))
  process.exitCode = 1
} finally {
  await context.close()
  await browser.close()
}
