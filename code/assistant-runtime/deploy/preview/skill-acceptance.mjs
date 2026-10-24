// Local disposable fixture only. No real business data, credentials or traces saved.
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import assert from 'node:assert/strict'

const require = createRequire(import.meta.url)
const { chromium } = require('playwright')
const site = process.env.HBCN_SKILL_TEST_URL || 'http://127.0.0.1:5178'
assert(process.argv.includes('--local-fixture'), 'Run only against tests.live_assistant_acceptance --browser-fixture')
assert(['127.0.0.1', 'localhost'].includes(new URL(site).hostname), 'Synthetic accounts are loopback-only')
const live = process.argv.includes('--live')
const collaborationOnly = process.argv.includes('--collaboration-only')
assert(!collaborationOnly || !live, 'Collaboration-only acceptance must not call the model')
const browser = await chromium.launch({ channel: process.env.HBCN_BROWSER_CHANNEL || 'msedge', headless: true })
const passed = [], errors = []
let skillId, roomId, page, skillDesktopScreenshot, mobileChatScreenshot, compactChatScreenshot
let roomDetailReads = 0
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
let stage = 'login', runRequests = 0
const start = (name) => { stage = name; console.log(JSON.stringify({ stage })) }
const pass = () => passed.push(stage)
async function api(path, method = 'GET', body) {
  return page.evaluate(async ({ path, method, body }) => {
    const response = await fetch(`/api/assistant/v1${path}`, { method,
      headers: { Authorization: `Bearer ${localStorage.getItem('token')}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}),
    })
    return { status: response.status, body: await response.json().catch(() => null) }
  }, { path, method, body })
}
try {
  page = await context.newPage()
  page.on('pageerror', (error) => { errors.push('uncaught_page_error'); console.error(error.message.slice(0, 300)) })
  page.on('request', (request) => { if (request.method() === 'POST' && /\/runs$/.test(new URL(request.url()).pathname)) runRequests++ })
  page.on('request', (request) => {
    if (roomId && request.method() === 'GET' && new URL(request.url()).pathname === `/api/assistant/v1/sessions/${roomId}`) roomDetailReads++
  })
  await page.goto(`${site}/login`)
  await page.getByPlaceholder('用户名', { exact: true }).fill('acceptance-owner')
  await page.getByPlaceholder('密码', { exact: true }).fill('local-acceptance-only')
  await page.getByRole('button', { name: /登\s*录/ }).click()
  await page.waitForURL((url) => url.pathname !== '/login')
  await page.goto(`${site}/assistant?task_code=SYNTHETIC-COLLAB-1`)
  await page.getByRole('button', { name: '发送消息' }).waitFor()

  start('S15_unsent_draft_requires_confirmation')
  const input = page.locator('.hy-composer textarea')
  await input.fill('只针对当前审核任务的草稿')
  await page.getByRole('button', { name: /新建会话/ }).click()
  let confirmation = page.getByRole('dialog', { name: '当前草稿尚未发送' })
  await confirmation.getByRole('button', { name: '继续编辑' }).click()
  assert.equal(await input.inputValue(), '只针对当前审核任务的草稿')
  assert.equal(runRequests, 0)
  await page.getByRole('button', { name: /新建会话/ }).click()
  confirmation = page.getByRole('dialog', { name: '当前草稿尚未发送' })
  await confirmation.getByRole('button', { name: '清空并切换' }).click()
  assert.equal(await input.inputValue(), '')
  assert.equal(runRequests, 0)
  pass()

  start('E01_expert_directory_before_room')
  await page.getByRole('button', { name: '专家与成员' }).click()
  let drawer = page.getByRole('dialog', { name: /专家与协作/ })
  await drawer.getByRole('searchbox', { name: '搜索专家' }).fill('隔离测试')
  await drawer.getByText('仅用于隔离测试', { exact: true }).waitFor()
  assert(await drawer.getByRole('button', { name: /邀请加入/ }).isDisabled())
  await drawer.locator('.ant-drawer-close').click()
  await drawer.waitFor({ state: 'hidden' })
  pass()

  start('S18_mobile_collaboration_invite_and_members')
  const createdRoom = await api('/sessions', 'POST', { title: '手机端协作验收', task_code: 'SYNTHETIC-COLLAB-1' })
  assert.equal(createdRoom.status, 201)
  roomId = createdRoom.body.id
  await page.goto(`${site}/assistant?session_id=${roomId}`)
  await page.getByText('手机端协作验收', { exact: true }).first().waitFor()
  assert.equal(new URL(page.url()).searchParams.get('session_id'), String(roomId), 'The selected room stays addressable')
  assert.equal(roomDetailReads, 1, 'Opening a room loads its detail once')
  await page.reload()
  await page.getByText('手机端协作验收', { exact: true }).first().waitFor()
  assert.equal(new URL(page.url()).searchParams.get('session_id'), String(roomId), 'Refresh keeps the selected room')
  assert.equal(roomDetailReads, 2, 'Refresh reloads the room once, without duplicate history requests')
  assert.equal(runRequests, 0, 'Opening or refreshing a room must not start an AI run')
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: '专家与成员' }).click()
  drawer = page.getByRole('dialog', { name: /专家与协作/ })
  start('S27_empty_member_roster_guides_owner_to_experts')
  await drawer.getByRole('tab', { name: /会话成员/ }).click()
  await drawer.getByText('当前只有你一位审核人员', { exact: true }).waitFor()
  await drawer.getByRole('button', { name: '浏览专家库' }).click()
  await drawer.getByRole('searchbox', { name: '搜索专家' }).waitFor()
  pass()
  start('S18_mobile_collaboration_invite_and_members')
  await drawer.getByRole('searchbox', { name: '搜索专家' }).fill('隔离测试')
  await drawer.getByText('仅用于隔离测试', { exact: true }).waitFor()
  let panelBounds = await drawer.boundingBox()
  assert(panelBounds && panelBounds.x >= 0 && panelBounds.x + panelBounds.width <= 391,
    `Expert drawer must fit the mobile viewport: ${JSON.stringify(panelBounds)}`)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    'Expert directory must not cause horizontal page overflow')
  const collaborationDirectoryScreenshot = join(tmpdir(), 'huiyan-experts-mobile.png')
  await page.screenshot({ path: collaborationDirectoryScreenshot })
  const inviteButton = drawer.getByRole('button', { name: /邀请加入/ })
  assert.equal(await inviteButton.isDisabled(), false)
  await inviteButton.click()
  const inviteConfirmation = page.getByRole('dialog', { name: /邀请.*加入当前审核会话/ })
  panelBounds = await inviteConfirmation.boundingBox()
  assert(panelBounds && panelBounds.x >= 0 && panelBounds.x + panelBounds.width <= 391,
    `Invite confirmation must fit the mobile viewport: ${JSON.stringify(panelBounds)}`)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    'Invite confirmation must not cause horizontal page overflow')
  await page.waitForTimeout(300)
  const inviteConfirmationScreenshot = join(tmpdir(), 'huiyan-invite-confirmation-mobile.png')
  await page.screenshot({ path: inviteConfirmationScreenshot })
  await inviteConfirmation.getByRole('button', { name: /取\s*消/ }).click()
  await drawer.getByRole('tab', { name: /会话成员/ }).click()
  await drawer.getByText('创建审核人员 · 管理成员', { exact: true }).waitFor()
  assert((await drawer.boundingBox())?.width <= 391)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    'Members tab must not cause horizontal page overflow')
  const collaborationScreenshot = join(tmpdir(), 'huiyan-collaboration-mobile.png')
  await page.screenshot({ path: collaborationScreenshot })
  await drawer.locator('.ant-drawer-close').click()
  await drawer.waitFor({ state: 'hidden' })
  await page.setViewportSize({ width: 1440, height: 1000 })
  pass()

  start('S24_mobile_chat_composer_and_history')
  await page.setViewportSize({ width: 390, height: 844 })
  const chatBounds = await page.locator('.hy-chat-scroll').boundingBox()
  const composerBounds = await page.locator('.hy-composer').boundingBox()
  const composerInputBounds = await input.boundingBox()
  const sendButtonBounds = await page.getByRole('button', { name: '发送消息' }).boundingBox()
  const mobileLayout = await page.evaluate(() => ({
    viewport: { width: innerWidth, height: innerHeight }, scroll: { x: scrollX, y: scrollY, width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight },
    boxes: Object.fromEntries(['#root', '.ant-layout', '.ant-layout-content', '.hy-assistant', '.hy-main', '.hy-chat-scroll', '.hy-composer']
      .map((selector) => {
        const element = document.querySelector(selector)
        if (!element) return [selector, null]
        const rect = element.getBoundingClientRect()
        const style = getComputedStyle(element)
        return [selector, { x: rect.x, y: rect.y, width: rect.width, height: rect.height, cssHeight: style.height, minHeight: style.minHeight, overflow: style.overflow }]
      })),
  }))
  const mobileStyles = await page.evaluate(() => {
    const title = document.querySelector('.hy-welcome h1')
    const suggestion = document.querySelector('.hy-suggestions button')
    return {
      titleFontSize: title && getComputedStyle(title).fontSize,
      titleLetterSpacing: title && getComputedStyle(title).letterSpacing,
      suggestionRadius: suggestion && getComputedStyle(suggestion).borderTopLeftRadius,
    }
  })
  console.log(JSON.stringify({ stage, mobileLayout }))
  mobileChatScreenshot = join(tmpdir(), 'huiyan-chat-mobile.png')
  await page.screenshot({ path: mobileChatScreenshot })
  assert(chatBounds && composerBounds && chatBounds.y + chatBounds.height <= composerBounds.y + 1,
    `Chat scroll area must not overlap composer: ${JSON.stringify({ chatBounds, composerBounds, mobileLayout })}`)
  assert(composerInputBounds && composerInputBounds.x >= 0 && composerInputBounds.x + composerInputBounds.width <= 391
    && composerInputBounds.y >= 0 && composerInputBounds.y + composerInputBounds.height <= 845,
  `Composer input must fit the mobile viewport: ${JSON.stringify({ composerInputBounds, mobileLayout })}`)
  assert(sendButtonBounds && sendButtonBounds.x >= 0 && sendButtonBounds.x + sendButtonBounds.width <= 391
    && sendButtonBounds.y + sendButtonBounds.height <= 845,
  `Send action must fit the mobile viewport: ${JSON.stringify({ sendButtonBounds, mobileLayout })}`)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    'Mobile assistant chat must not cause horizontal page overflow')
  assert.equal(mobileStyles.titleFontSize, '30px')
  assert(['normal', '0px'].includes(mobileStyles.titleLetterSpacing),
    `Welcome heading must not use nonzero tracking: ${JSON.stringify(mobileStyles)}`)
  assert(Number.parseFloat(mobileStyles.suggestionRadius) <= 8,
    `Suggestion tiles must use compact card corners: ${JSON.stringify(mobileStyles)}`)
  await page.getByRole('button', { name: '打开会话记录' }).click()
  const mobileHistory = page.getByRole('dialog', { name: '会话记录' })
  await mobileHistory.getByText('手机端协作验收', { exact: true }).waitFor()
  await page.waitForFunction(() => Array.from(document.querySelectorAll('.ant-drawer-open .ant-drawer-content-wrapper'))
    .some((element) => element.getBoundingClientRect().x >= 0))
  const historyBounds = await mobileHistory.boundingBox()
  assert(historyBounds && historyBounds.x >= 0 && historyBounds.x + historyBounds.width <= 391,
    `History drawer must fit the mobile viewport: ${JSON.stringify(historyBounds)}`)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    'Mobile history drawer must not cause horizontal page overflow')
  await mobileHistory.locator('.ant-drawer-close').click()
  await mobileHistory.waitFor({ state: 'hidden' })
  pass()

  start('S25_compact_mobile_composer_visibility')
  await page.setViewportSize({ width: 360, height: 640 })
  const compactChat = await page.locator('.hy-chat-scroll').boundingBox()
  const compactComposer = await page.locator('.hy-composer').boundingBox()
  const compactInput = await input.boundingBox()
  const compactSend = await page.getByRole('button', { name: '发送消息' }).boundingBox()
  assert(compactChat && compactComposer && compactChat.y + compactChat.height <= compactComposer.y + 1,
    `Compact chat and composer must not overlap: ${JSON.stringify({ compactChat, compactComposer })}`)
  assert(compactInput && compactInput.y >= 0 && compactInput.y + compactInput.height <= 641,
    `Composer input must remain visible at 360x640: ${JSON.stringify(compactInput)}`)
  assert(compactSend && compactSend.y >= 0 && compactSend.y + compactSend.height <= 641,
    `Send action must remain visible at 360x640: ${JSON.stringify(compactSend)}`)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    'Compact assistant viewport must not cause horizontal page overflow')
  compactChatScreenshot = join(tmpdir(), 'huiyan-chat-compact-mobile.png')
  await page.screenshot({ path: compactChatScreenshot })
  pass()
  await page.setViewportSize({ width: 1440, height: 1000 })

  if (!collaborationOnly) {
  start('S01_S02_create_and_persist')
  await input.fill('请保留这条草稿')
  await page.getByRole('button', { name: '业务技能', exact: true }).click()
  drawer = page.getByRole('dialog', { name: '业务技能库' })
  await drawer.getByRole('button', { name: '新建技能', exact: true }).click()
  let editor = page.getByRole('dialog', { name: '新建个人技能' })
  await editor.getByRole('textbox', { name: '技能名称' }).fill('浏览器验收币种核对')
  await editor.getByRole('textbox', { name: '用途说明' }).fill('核对合成任务的币种金额')
  await editor.getByRole('textbox', { name: '执行指引' }).fill('答复开头写“材料核对结果”。读取授权证据，核对币种金额、标明引用并提示由有权限人员确认。')
  const [createdResponse] = await Promise.all([
    page.waitForResponse((response) => /\/v1\/skills$/.test(new URL(response.url()).pathname) && response.request().method() === 'POST'),
    editor.getByRole('button', { name: '保存技能' }).click(),
  ])
  assert.equal(createdResponse.status(), 201)
  skillId = (await createdResponse.json()).id
  let detail = page.getByRole('dialog', { name: '浏览器验收币种核对', exact: true })
  await detail.getByText('执行指引', { exact: true }).waitFor()
  pass()

  start('S06_S07_choose_preserves_draft_and_requires_send')
  await detail.getByRole('button', { name: '使用此技能' }).click()
  assert.equal(await input.inputValue(), '请保留这条草稿')
  assert.equal(runRequests, 0)
  await input.fill('')
  assert(await page.getByRole('button', { name: '发送消息' }).isDisabled())
  await page.getByRole('button', { name: '填入建议问题' }).click()
  assert((await input.inputValue()).includes('浏览器验收币种核对'))
  assert.equal(runRequests, 0)
  pass()

  start('S03_S10_edit_bookmark_export')
  await page.getByRole('button', { name: '业务技能', exact: true }).click()
  await drawer.getByRole('searchbox', { name: '搜索技能' }).fill('浏览器验收')
  await drawer.getByRole('button', { name: '查看 浏览器验收币种核对', exact: true }).click()
  await detail.getByRole('button', { name: /编辑技能/ }).click()
  editor = page.getByRole('dialog', { name: '编辑个人技能' })
  await editor.getByRole('textbox', { name: '用途说明' }).fill('更新后核对合成任务币种和金额')
  await editor.getByRole('button', { name: '保存技能' }).click()
  await detail.getByText('更新后核对合成任务币种和金额', { exact: true }).waitFor()
  assert.equal((await api(`/skills/${skillId}`)).body.revision, 2)
  await detail.getByRole('button', { name: '导出 SKILL.md' }).click()
  await detail.getByText('标准技能文本 · 可复制保存为 SKILL.md', { exact: true }).waitFor()
  await detail.locator('.ant-modal-close').click()
  await drawer.getByRole('button', { name: '收藏 浏览器验收币种核对', exact: true }).click()
  await drawer.getByRole('button', { name: '移除收藏 浏览器验收币种核对', exact: true }).waitFor()
  assert((await api('/skill-library')).body.find((skill) => skill.id === skillId).installed)
  pass()

  start('layout_desktop_mobile')
  skillDesktopScreenshot = join(tmpdir(), 'huiyan-skills-desktop.png')
  await page.screenshot({ path: skillDesktopScreenshot })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.waitForFunction(() => {
    const el = document.querySelector('.hy-skill-panel')
    return el && el.getBoundingClientRect().width <= window.innerWidth + 1
  })
  const bounds = await drawer.boundingBox()
  assert(bounds && bounds.width <= 391, `Drawer must fit the mobile viewport: ${bounds?.width}`)
  assert(await page.locator('.hy-skill-grid').evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(' ').length === 1))
  await page.screenshot({ path: join(tmpdir(), 'huiyan-skills-mobile.png') })
  await page.setViewportSize({ width: 1440, height: 1000 })
  await drawer.locator('.ant-drawer-close').click()
  pass()

  start('S15_mobile_confirmation_fit')
  await page.setViewportSize({ width: 390, height: 844 })
  await input.fill('手机端审核草稿')
  await page.getByRole('button', { name: '打开会话记录' }).click()
  const mobileHistory = page.getByRole('dialog', { name: '会话记录' })
  await mobileHistory.getByRole('button', { name: /新建会话/ }).click()
  const mobileConfirmation = page.getByRole('dialog', { name: '当前草稿尚未发送' })
  const modalBounds = await mobileConfirmation.boundingBox()
  assert(modalBounds && modalBounds.x >= 0 && modalBounds.x + modalBounds.width <= 391,
    `Draft confirmation must fit the mobile viewport: ${JSON.stringify(modalBounds)}`)
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
    'Draft confirmation must not cause horizontal page overflow')
  await mobileConfirmation.getByRole('button', { name: '继续编辑' }).click()
  assert.equal(await input.inputValue(), '手机端审核草稿')
  await mobileHistory.getByRole('button', { name: /新建会话/ }).click()
  await page.getByRole('dialog', { name: '当前草稿尚未发送' }).getByRole('button', { name: '清空并切换' }).click()
  assert.equal(await input.inputValue(), '')
  assert.equal(runRequests, 0)
  await page.setViewportSize({ width: 1440, height: 1000 })
  pass()

  if (live) {
    start('S08_A04_real_hsbc_skill_answer')
    await input.fill('这是合成测试。请使用选中的技能，读取任务证据，以数字说明币种和金额，标注本轮引用，提醒由有权限人员确认。不要查询外部法规。')
    await page.getByRole('button', { name: '发送消息' }).click()
    await page.getByText('复制答复', { exact: true }).waitFor({ timeout: 400000 })
    assert.equal(runRequests, 1)
    const messages = await page.locator('.hy-markdown').allTextContents()
    assert(messages.some((answer) => answer.includes('USD') && answer.includes('100') && answer.includes('材料核对结果')))
    const rooms = await api('/sessions')
    roomId = rooms.body.find((room) => room.task_code === 'SYNTHETIC-COLLAB-1')?.id
    assert(roomId)
    const room = await api(`/sessions/${roomId}`)
    assert(room.body.messages.at(-1).citations.length > 0)
    pass()
  }

  start('S11_cancel_then_confirm_delete')
  await page.getByRole('button', { name: '业务技能', exact: true }).click()
  await drawer.getByRole('button', { name: '查看 浏览器验收币种核对', exact: true }).click()
  await detail.getByRole('button', { name: '删除技能' }).click()
  confirmation = page.getByRole('dialog', { name: '删除技能「浏览器验收币种核对」？' })
  await confirmation.getByRole('button', { name: /取\s*消/ }).click()
  assert.equal((await api(`/skills/${skillId}`)).status, 200)
  await detail.getByRole('button', { name: '删除技能' }).click()
  confirmation = page.getByRole('dialog', { name: '删除技能「浏览器验收币种核对」？' })
  await confirmation.getByRole('button', { name: '确认删除技能' }).click()
  await drawer.getByText('没有匹配技能，试试其他关键词', { exact: true }).waitFor()
  assert.equal((await api(`/skills/${skillId}`)).status, 404)
  await drawer.locator('.ant-drawer-close').click()
  assert.equal(await page.locator('.hy-selected-skill').count(), 0)
  pass()
  }
  assert.equal(errors.length, 0)
  console.log(JSON.stringify({ passed: true, stages: passed, real_model: live, browser_errors: errors.length,
    screenshots: collaborationOnly
      ? [collaborationDirectoryScreenshot, inviteConfirmationScreenshot, collaborationScreenshot, mobileChatScreenshot, compactChatScreenshot]
      : [skillDesktopScreenshot, join(tmpdir(), 'huiyan-skills-mobile.png'), collaborationDirectoryScreenshot, inviteConfirmationScreenshot, collaborationScreenshot] }))
} catch (error) {
  // Only the stage and exception class are public; do not dump page/network bodies.
  console.error(JSON.stringify({ passed: false, stage, error: error?.name || 'Error', reason: error?.message?.slice(0, 1600) }))
  process.exitCode = 1
} finally {
  if (page && skillId) {
    const current = await api(`/skills/${skillId}`).catch(() => null)
    if (current?.status === 200) await api(`/skills/${skillId}?revision=${current.body.revision}`, 'DELETE').catch(() => null)
  }
  if (page && roomId) await api(`/sessions/${roomId}`, 'DELETE').catch(() => null)
  await context.close()
  await browser.close()
}
