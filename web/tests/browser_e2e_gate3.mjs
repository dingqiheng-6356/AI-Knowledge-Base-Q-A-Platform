/** Gate 3 UI revamp: real-browser flow against the running Vite dev server
 *  (same-origin /api proxy) and the real FastAPI backend, through the locally
 *  installed Chrome via playwright-core. Screenshots are genuine renders and
 *  each one is hashed into the evidence so identical screenshots are visible.
 *
 *  Uses the INDEPENDENT QA student account from the local .env; the showcase
 *  account is never used for test traffic. Passwords are read locally, typed
 *  into the form and never printed, logged or stored in any evidence file.
 */
import { chromium } from 'playwright-core'
import { readFileSync, mkdirSync, writeFileSync, rmSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = resolve(HERE, '../..')
const SHOTS = resolve(ROOT, 'logs/gate3_ui_screenshots')
// Clear only this generated screenshot folder so stale shots never look like evidence.
rmSync(SHOTS, { recursive: true, force: true })
mkdirSync(SHOTS, { recursive: true })

const BASE = process.env.GATE3_BASE_URL || 'http://127.0.0.1:5173'
const CHROME = process.env.GATE3_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const envText = readFileSync(resolve(ROOT, '.env'), 'utf8')
const envVal = (key) => new RegExp(`^${key}=(.*)$`, 'm').exec(envText)?.[1]?.trim()
const QA_USER = envVal('GATE3_QA_USERNAME') || 'gate3_ui_qa'
const PASSWORD = envVal('GATE3_QA_PASSWORD')
const DEMO_PASSWORD = envVal('DEMO_STUDENT_PASSWORD')
if (!PASSWORD) throw new Error('GATE3_QA_PASSWORD missing from local .env')

const records = []
const assertions = []
const lines = []
const hashes = {}
function record(step, fields = {}) {
  const item = { step, ...fields }
  records.push(item)
  const line = JSON.stringify(item)
  lines.push(line)
  console.log(line)
}
function expect(ok, label) {
  if (!ok) throw new Error(`ASSERTION FAILED: ${label}`)
  assertions.push(label)
  record('assertion', { label, passed: true })
}
async function shot(page, name) {
  const path = resolve(SHOTS, name)
  await page.screenshot({ path, fullPage: false })
  const sha256 = createHash('sha256').update(readFileSync(path)).digest('hex')
  hashes[name] = sha256
  record('screenshot', { file: `logs/gate3_ui_screenshots/${name}`, sha256,
    url: page.url(), viewport: page.viewportSize() })
}
async function shotTarget(target, name, viewport = 'popup') {
  const path = resolve(SHOTS, name)
  await target.screenshot({ path })
  const sha256 = createHash('sha256').update(readFileSync(path)).digest('hex')
  hashes[name] = sha256
  record('screenshot', { file: `logs/gate3_ui_screenshots/${name}`, sha256, viewport })
}
async function sha(name) { return hashes[name] }

const browser = await chromium.launch({
  executablePath: CHROME,
  headless: false,
  args: ['--no-first-run', '--no-default-browser-check', '--disable-features=Translate'],
})
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
const page = await context.newPage()
page.setDefaultTimeout(20000)
let convId = 0
let failure = null

try {
  // 1. login (independent QA account); direct /login has no expired-session notice
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => location.pathname === '/login')
  expect(await page.locator('#username').count() === 1 && await page.locator('#password').count() === 1,
    '未登录跳登录页，含账号/密码输入')
  await shot(page, '01_login.png')
  await page.fill('#username', QA_USER)
  await page.fill('#password', PASSWORD)
  await page.click('button[type=submit]')
  await page.waitForFunction(() => location.pathname === '/courses')
  await page.locator('.course-card').first().waitFor()
  record('login', { url: page.url(), account: QA_USER, password_in_evidence: false })

  // 2. courses + document list + parse limitations
  // Gate 4: the demo course (id 1) now holds only real course material; the
  // TXT/excerpt citation chain is tested in the isolated DS2026_TEST course.
  const courseList = await (await context.request.get(`${BASE}/api/courses`)).json()
  const testCourseId = courseList.courses.find((c) => c.code === 'DS2026_TEST')?.id || 1
  record('isolated_test_course', { code: 'DS2026_TEST', course_id: testCourseId })
  const courseText = await page.locator('.course-grid').innerText()
  expect(courseText.includes('DS2026'), '课程页展示可访问课程 DS2026')
  expect(courseText.includes('资料清单') && courseText.includes('解析限制'), '课程页有资料清单与解析限制说明')
  expect(courseText.includes('course_qa_citation_notes.txt') || courseText.includes('hello_algo'),
    '资料清单来自真实 /courses/{id}/documents')
  await shot(page, '02_courses.png')

  // 3. course -> chat -> new conversation (real /conversations)
  await page.locator('.course-card').first().click()
  await page.waitForFunction(() => location.pathname.startsWith('/chat/'))
  await page.locator('.new-conv').waitFor()
  const qaBefore = await (await context.request.get(`${BASE}/api/conversations`)).json()
  record('qa_history_before', { conversations: qaBefore.conversations.length })
  await page.locator('.new-conv').click()
  await page.waitForFunction(() => /^\/chat\/\d+\/\d+$/.test(location.pathname))
  convId = Number(page.url().split('/').pop())
  await page.locator('.conv-item').first().waitFor()
  record('new_conversation', { conversation_id: convId,
    sidebar_items: await page.locator('.conv-item').count() })
  expect(convId > 0 && await page.locator('.conv-item').count() >= 1,
    '新建对话返回真实 id 并出现在历史栏')
  await shot(page, '03_chat_history.png')

  // 4. input validation
  await page.fill('.composer-input', '   ')
  expect(await page.locator('.send-btn').isDisabled(), '空白问题禁止提交')
  await page.fill('.composer-input', '数据结构'.repeat(501))
  const meta = await page.locator('.composer-meta').innerText()
  expect((await page.locator('.send-btn').isDisabled()) && meta.includes('问题过长'),
    '超长问题中文提示并禁止提交')
  await page.fill('.composer-input', '')

  // 4b. safe markdown renderer contract (real module through the dev server)
  const mdCheck = await page.evaluate(async () => {
    const m = await import('/src/utils/markdown.ts')
    const text = '**粗体** 和 *斜体*，见 [1]。\n\n`行内 [1]`\n\n```text\n代码块 [1]\n```\n\n1. 一\n2. 二\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n> 引用\n\n<img src=x onerror=alert(1)>'
    const html = m.renderAnswer(text, [{ id: 1, source_id: 97 }])
    const d = document.createElement('div'); d.innerHTML = html
    return {
      strong: d.querySelectorAll('strong').length, em: d.querySelectorAll('em').length,
      p: d.querySelectorAll('p').length, ol: d.querySelectorAll('ol').length,
      table: d.querySelectorAll('table').length, quote: d.querySelectorAll('blockquote').length,
      codeBlock: d.querySelectorAll('.code-block').length, copy: d.querySelectorAll('.copy-code').length,
      cites: d.querySelectorAll('.cite-link').length,
      citesInCode: d.querySelectorAll('code .cite-link, pre .cite-link').length,
      dangerousNodes: d.querySelectorAll('img, script, [onerror], [onclick]').length,
      sourceId: d.querySelector('.cite-link')?.dataset.sourceId,
    }
  })
  record('markdown_render_check', mdCheck)
  expect(mdCheck.strong === 1 && mdCheck.em === 1 && mdCheck.p > 0 && mdCheck.ol === 1
    && mdCheck.table === 1 && mdCheck.quote === 1 && mdCheck.codeBlock === 1
    && mdCheck.copy === 1, 'markdown-it + DOMPurify 支持粗体/斜体/列表/表格/引用/代码块与复制按钮')
  expect(mdCheck.cites === 1 && mdCheck.sourceId === '97'
    && mdCheck.citesInCode === 0 && mdCheck.dangerousNodes === 0,
    '只有正文 [n] 变成带真实 source_id 的按钮，代码内 [n] 与危险节点不受理')

  // 5. real question 1 + rendered Markdown
  await page.fill('.composer-input', '中序遍历是什么？')
  await page.locator('.send-btn').click()
  await page.locator('.bubble.assistant.status-pending').first().waitFor({ timeout: 15000 })
  expect(await page.locator('.send-btn').isDisabled(), '提交中禁止重复点击')
  expect(await page.locator('.pending-dots i').count() === 3, '生成中是轻量跳动点动画')
  await shot(page, '05_generating.png')
  await page.locator('.cite-link').first().waitFor({ timeout: 180000 })
  await page.waitForFunction(() => !document.querySelector('.bubble.assistant.status-pending'),
    null, { timeout: 180000 })
  const q1Status = (await page.locator('.bubble.assistant .status-pill').last().innerText()).trim()
  const q1Answer = await page.locator('.bubble.assistant .answer-text').last().innerText()
  const q1HtmlCheck = await page.locator('.bubble.assistant .answer-text').last().evaluate((el) => ({
    paragraphs: el.querySelectorAll('p').length,
    cites: el.querySelectorAll('.cite-link').length,
    citesInCode: el.querySelectorAll('code .cite-link, pre .cite-link').length,
    rawBold: el.textContent.includes('**'), rawFence: el.textContent.includes('```'),
  }))
  record('q1_answer', { status: q1Status, answer: q1Answer.slice(0, 400), ...q1HtmlCheck })
  expect(q1Status === '已回答' && q1HtmlCheck.cites > 0, '问题一真实 completed 且正文有可点击引用')
  expect(q1HtmlCheck.paragraphs > 0 && !q1HtmlCheck.rawBold && !q1HtmlCheck.rawFence,
    '回答按 Markdown 段落排版，不再显示 ** 与 ``` 原文')
  expect(q1HtmlCheck.citesInCode === 0, '代码中的 [n] 未变成引用按钮')
  await page.locator('.bubble.assistant').first().scrollIntoViewIfNeeded()
  await shot(page, '06_markdown_answer.png')

  // 6. inline citation -> right slide-out drawer
  const [srcResp] = await Promise.all([
    page.waitForResponse((r) => /\/api\/sources\/\d+$/.test(r.url())),
    page.locator('.cite-link').first().click(),
  ])
  const srcBody = await srcResp.json()
  await page.locator('.source-panel .snippet').waitFor()
  const panelText = await page.locator('.source-panel').innerText()
  record('source_drawer', { http_status: srcResp.status(), source_id: srcBody.source.source_id,
    filename: srcBody.source.source_filename, version: srcBody.source.version_no,
    page_start: srcBody.source.page_start, pdf_available: srcBody.source.pdf_available,
    pdf_page: srcBody.source.pdf_page, snippet_chars: (srcBody.source.snippet || '').length,
    overlay: await page.locator('.source-overlay').count(),
    drawer_width: await page.locator('.source-panel').evaluate((e) => Math.round(e.getBoundingClientRect().width)) })
  expect(srcResp.status() === 200 && srcBody.ok === true, 'GET /sources/{id} 返回真实来源详情')
  expect(await page.locator('.source-overlay').count() === 1
    && await page.locator('.source-panel').count() === 1, '来源详情是右侧抽屉 + 遮罩，不挤压正文')
  expect(panelText.includes(srcBody.source.source_filename) && panelText.includes('原文片段'),
    '抽屉显示文件名、版本、页码与原文片段')
  expect(srcBody.source.pdf_available === true && Number.isInteger(srcBody.source.pdf_page),
    'PDF 来源给出真实物理页')
  expect(await page.locator('.pdf-preview').count() === 0, 'PDF 预览默认收起')
  await page.locator('.preview-toggle').click()
  expect(await page.locator('.pdf-preview').count() === 1, 'PDF 预览可展开')
  await page.locator('.preview-toggle').click()
  expect(await page.locator('.pdf-preview').count() === 0, 'PDF 预览可收起')
  await shot(page, '07_source_drawer_pdf.png')

  // 7. open PDF at its real physical page
  const [popup] = await Promise.all([
    page.waitForEvent('popup'),
    page.locator('.pdf-actions .btn-primary').click(),
  ])
  const pdfUrl = popup.url()
  await popup.waitForLoadState('domcontentloaded').catch(() => {})
  await popup.waitForTimeout(8000)
  const fileResp = await context.request.get(pdfUrl.split('#')[0])
  const pdfBytes = await fileResp.body()
  record('pdf_open', { url: pdfUrl, http_status: fileResp.status(),
    content_type: fileResp.headers()['content-type'], bytes: pdfBytes.length,
    is_pdf: pdfBytes.subarray(0, 4).toString() === '%PDF' })
  expect(pdfUrl.includes(`#page=${srcBody.source.pdf_page}`), 'PDF 链接定位到引用对应的物理页')
  expect(fileResp.status() === 200 && pdfBytes.subarray(0, 4).toString() === '%PDF',
    '受控 PDF 文件真实返回 PDF 字节')
  await shotTarget(popup, '08_pdf_page.png')
  await popup.close()
  await page.locator('.source-overlay').click({ position: { x: 200, y: 300 } })
  expect(await page.locator('.source-panel').count() === 0, '点击遮罩可关闭来源抽屉')

  // 8. real follow-up in the SAME conversation; code block rendering.
  //    Generation is a real model: it does not always emit a code fence.
  //    Bounded extra REAL questions are used (recorded honestly) until an
  //    answer actually contains one; no screenshot or answer is fabricated.
  const inspectAnswer = () => page.locator('.bubble.assistant .answer-text').last().evaluate((el) => ({
    codeBlocks: el.querySelectorAll('.code-block').length,
    pres: el.querySelectorAll('pre').length,
    copyButtons: el.querySelectorAll('.copy-code').length,
    listItems: el.querySelectorAll('li').length,
    rawFence: el.textContent.includes('```'),
    citesInCode: el.querySelectorAll('code .cite-link, pre .cite-link').length,
  }))
  const ask = async (question) => {
    const before = await page.locator('.bubble.assistant').count()
    await page.fill('.composer-input', question)
    await page.locator('.send-btn').click()
    await page.waitForFunction((n) => {
      const bubbles = [...document.querySelectorAll('.bubble.assistant')]
      return bubbles.length === n + 1 && !document.querySelector('.bubble.assistant.status-pending')
    }, before, { timeout: 180000 })
    return { question, status: (await page.locator('.bubble.assistant .status-pill').last().innerText()).trim(),
      answer: (await page.locator('.bubble.assistant .answer-text').last().innerText()).slice(0, 600),
      ...(await inspectAnswer()) }
  }
  const attempts = []
  for (const question of ['举一个三节点的例子',
    '举一个三节点的例子，用代码块画出这棵树并给出遍历顺序',
    '请用代码块写出中序遍历的伪代码']) {
    const r = await ask(question)
    attempts.push(r)
    record('followup_attempt', { conversation_id: convId, ...r })
    if (r.codeBlocks >= 1) break
  }
  const q2 = attempts[0]
  const q2Check = attempts.at(-1)
  const detail = await (await context.request.get(`${BASE}/api/conversations/${convId}`)).json()
  const assistantMessages = detail.messages.filter((m) => m.role === 'assistant')
  const mainTurns = await page.locator('.bubble.assistant').count()
  record('q2_followup', { status: q2.status, db_status: assistantMessages.at(-1)?.status,
    db_sources: assistantMessages.at(-1)?.sources?.length, turns: detail.turns.length,
    attempts: attempts.length, code_block_attempts: attempts.map((a) => ({ question: a.question,
      status: a.status, codeBlocks: a.codeBlocks })) })
  expect(q2.status === '已回答' && (assistantMessages.at(-1)?.sources?.length || 0) > 0
    && detail.turns.length >= 2,
    '追问真实返回 completed，同一对话内形成多轮真实 turn 且 sources 非空')
  expect(q2Check.codeBlocks >= 1 && q2Check.pres >= 1 && q2Check.copyButtons >= 1
    && !q2Check.rawFence && q2Check.citesInCode === 0,
    '真实追问回答的代码围栏渲染为等宽代码块 + 复制按钮，不再是 ``` 原文')
  const copyBtn = page.locator('.copy-code').last()
  await copyBtn.scrollIntoViewIfNeeded()
  await copyBtn.click()
  expect((await copyBtn.innerText()).includes('已复制'), '代码块复制按钮给出反馈')
  await page.locator('.bubble.assistant').last().scrollIntoViewIfNeeded()
  await shot(page, '09_followup_codeblock.png')

  // 9. feedback selected, scrolled into the viewport before screenshotting
  const fbBtn = page.locator('.bubble.assistant').last().locator('.feedback-btn', { hasText: '有帮助' })
  await fbBtn.click()
  const selected = page.locator('.feedback-btn.selected').last()
  await selected.waitFor()
  await selected.scrollIntoViewIfNeeded()
  const box = await selected.boundingBox()
  const savedText = await page.locator('.feedback-saved').last().innerText()
  expect(!!box && box.y >= 0 && box.y + box.height <= 900,
    '被选中的反馈 pill 滚动到视口内')
  expect(savedText.includes('已记录'), '选中后显示「已记录」提示')
  const afterFeedback = await (await context.request.get(`${BASE}/api/conversations/${convId}`)).json()
  const fb = afterFeedback.messages.filter((m) => m.role === 'assistant').at(-1)?.feedback_type
  record('feedback_submit', { type: fb, label: savedText, selected_in_view: !!box })
  expect(fb === 'helpful', '反馈提交后后端历史接口可读回 helpful')
  await shot(page, '10_feedback_selected.png')

  // 10. refresh keeps history + feedback visible
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.waitForFunction((n) => document.querySelectorAll('.bubble.assistant').length === n,
    mainTurns, { timeout: 20000 })
  const selectedAfter = page.locator('.feedback-btn.selected').last()
  await selectedAfter.waitFor()
  await selectedAfter.scrollIntoViewIfNeeded()
  record('after_refresh', { turns: await page.locator('.turn').count(),
    feedback_selected: await page.locator('.feedback-btn.selected').count(),
    saved_text: await page.locator('.feedback-saved').last().innerText() })
  expect((await page.locator('.turn').count()) === mainTurns, '刷新后全部真实历史对话仍在')
  expect((await page.locator('.feedback-btn.selected').count()) > 0, '刷新后反馈仍回显')
  await shot(page, '11_after_refresh.png')

  // 10b. re-login still reads the feedback from the server
  await page.locator('.topbar-right .btn').click()
  await page.waitForFunction(() => location.pathname === '/login')
  await page.fill('#username', QA_USER)
  await page.fill('#password', PASSWORD)
  await page.click('button[type=submit]')
  await page.waitForFunction(() => location.pathname === '/courses')
  await page.goto(`${BASE}/chat/1/${convId}`, { waitUntil: 'domcontentloaded' })
  await page.locator('.feedback-btn.selected').last().waitFor()
  await page.locator('.feedback-btn.selected').last().scrollIntoViewIfNeeded()
  record('after_relogin_feedback', { selected: await page.locator('.feedback-btn.selected').count() })
  expect((await page.locator('.feedback-btn.selected').count()) > 0, '重新登录后反馈仍回显')
  // Element-level capture: visibly distinct from the refresh screenshot, and
  // focused on the selected pill + "已记录" state instead of an identical page.
  await shotTarget(page.locator('.feedback-bar').last(), '11b_relogin_feedback.png', 'element')

  // 11. TXT citation in the QA account (isolated test course): snippet yes, PDF button no
  await page.goto(`${BASE}/chat/${testCourseId}`, { waitUntil: 'domcontentloaded' })
  await page.locator('.new-conv').click()
  await page.waitForFunction(() => /^\/chat\/\d+\/\d+$/.test(location.pathname))
  const txtConv = Number(page.url().split('/').pop())
  await page.fill('.composer-input', 'TXT 资料能跳转到 PDF 的某一页吗？')
  await page.locator('.send-btn').click()
  await page.waitForFunction(() => {
    const b = [...document.querySelectorAll('.bubble.assistant')]
    return b.length === 1 && !document.querySelector('.bubble.assistant.status-pending')
  }, null, { timeout: 180000 })
  const txtDetail = await (await context.request.get(`${BASE}/api/conversations/${txtConv}`)).json()
  const txtRef = txtDetail.messages.filter((m) => m.role === 'assistant')
    .flatMap((m) => m.sources || []).find((s) => s.source_filename.toLowerCase().endsWith('.txt'))
  record('txt_source_lookup', { conversation_id: txtConv,
    sources: txtDetail.messages.filter((m) => m.role === 'assistant').flatMap((m) => m.sources || [])
      .map((s) => ({ source_id: s.source_id, filename: s.source_filename })),
    txt_source_id: txtRef?.source_id ?? null })
  expect(!!txtRef, '真实追问检索到 TXT 来源')
  const [txtResp] = await Promise.all([
    page.waitForResponse((r) => /\/api\/sources\/\d+$/.test(r.url())),
    page.locator(`.cite-link[data-source-id="${txtRef.source_id}"]`).first().click(),
  ])
  const txtBody = await txtResp.json()
  await page.locator('.source-panel .snippet').waitFor()
  const txtPanel = await page.locator('.source-panel').innerText()
  record('txt_source', { http_status: txtResp.status(), source_id: txtBody.source.source_id,
    format: txtBody.source.source_format, source_available: txtBody.source.source_available,
    pdf_available: txtBody.source.pdf_available, pdf_page: txtBody.source.pdf_page,
    pdf_url: txtBody.source.pdf_url, snippet_chars: (txtBody.source.snippet || '').length,
    pdf_button: await page.locator('.pdf-actions').count() })
  expect(txtBody.source.source_available === true && (txtBody.source.snippet || '').length > 0,
    'TXT 来源原文片段正常返回')
  expect(txtBody.source.pdf_available === false && txtBody.source.pdf_page === null
    && txtBody.source.pdf_url === null, 'TXT 来源 pdf_available=false / pdf_page=null / pdf_url=null')
  expect((await page.locator('.pdf-actions').count()) === 0 && txtPanel.includes('无 PDF'),
    'TXT 来源抽屉不显示 PDF 按钮')
  await shot(page, '12_txt_source.png')
  await page.locator('.source-panel .icon-btn').click()

  // 12. status-code Chinese mapping
  const mapping = await page.evaluate(async () => {
    const mod = await import('/src/api/client.ts')
    const cases = [[401, '登录已过期'], [404, '未找到该资源'], [409, '仍在处理'],
                   [422, '请求格式不正确'], [502, '生成/检索服务暂时不可用'],
                   [503, '服务依赖或配置暂不可用']]
    return cases.map(([status, frag]) => {
      const text = mod.describeError(new mod.ApiFailure(status, 'X', '', true))
      return { status, text, ok: text.includes(frag) }
    })
  })
  record('error_mapping', { cases: mapping })
  expect(mapping.every((x) => x.ok), '401/404/409/422/502/503 均有中文提示映射')

  // 12b. injected 503 -> failure keeps question -> same client_request_id retry
  await page.goto(`${BASE}/chat/1`, { waitUntil: 'domcontentloaded' })
  await page.locator('.new-conv').click()
  await page.waitForFunction(() => /^\/chat\/\d+\/\d+$/.test(location.pathname))
  const rids = []
  let injected = false
  await page.route('**/api/chat', async (route) => {
    const body = JSON.parse(route.request().postData() || '{}')
    rids.push(body.client_request_id)
    if (!injected) {
      injected = true
      await route.fulfill({ status: 503, contentType: 'application/json',
        body: JSON.stringify({ status: 'failed', code: 'CONFIG_ERROR',
          message: 'injected for UI error-path test only', retryable: true }) })
    } else {
      await route.continue()
    }
  })
  const failQuestion = '中序遍历的顺序是什么？'
  await page.fill('.composer-input', failQuestion)
  await page.locator('.send-btn').click()
  await page.locator('.composer-error').waitFor()
  const failText = await page.locator('.composer-error').innerText()
  const kept = await page.locator('.composer-input').inputValue()
  record('injected_503_error', { text: failText, kept_question: kept === failQuestion,
    note: '仅注入一次 UI 错误以验证错误分支；重试使用真实后端' })
  expect(failText.includes('服务依赖或配置暂不可用'), '503 给出中文提示')
  expect(kept === failQuestion, '失败后问题保留在输入框')
  await shot(page, '12b_failed_keeps_question.png')
  await page.locator('.composer-error .btn-small').click()
  await page.waitForFunction(() => {
    const b = [...document.querySelectorAll('.bubble.assistant')]
    return b.length === 1 && !document.querySelector('.bubble.assistant.status-pending')
  }, null, { timeout: 180000 })
  await page.unroute('**/api/chat')
  const retryStatus = (await page.locator('.bubble.assistant .status-pill').last().innerText()).trim()
  record('same_rid_retry', { client_request_ids: rids, status_after_retry: retryStatus })
  expect(rids.length === 2 && rids[0] === rids[1], '重试复用同一 client_request_id')
  expect(['已回答', '资料不足'].includes(retryStatus), '重试调用真实后端并得到终态回答')
  await shot(page, '12c_retry_result.png')

  // 12d. Gate 4 A/B in the real browser: the demo scope PDF citation opens page 3
  await page.goto(`${BASE}/chat/1`, { waitUntil: 'domcontentloaded' })
  await page.locator('.new-conv').click()
  await page.waitForFunction(() => /^\/chat\/\d+\/\d+$/.test(location.pathname))
  const scopeConv = Number(page.url().split('/').pop())
  await page.fill('.composer-input', '我们这门课期末需要掌握哪些排序算法？')
  await page.locator('.send-btn').click()
  await page.waitForFunction(() => {
    const b = [...document.querySelectorAll('.bubble.assistant')]
    return b.length === 1 && !document.querySelector('.bubble.assistant.status-pending')
  }, null, { timeout: 180000 })
  const scopeStatus = (await page.locator('.bubble.assistant .status-pill').last().innerText()).trim()
  const scopeText = await page.locator('.bubble.assistant .answer-text').last().innerText()
  const scopeDetail = await (await context.request.get(`${BASE}/api/conversations/${scopeConv}`)).json()
  const scopeRef = scopeDetail.messages.filter((m) => m.role === 'assistant')
    .flatMap((m) => m.sources || []).find((s) =>
      s.source_filename === '数据结构期末复习范围_演示用.pdf' && s.page_start === 3)
  record('scope_answer', { conversation_id: scopeConv, status: scopeStatus,
    answer_excerpt: scopeText.slice(0, 240), page3_source_id: scopeRef?.source_id ?? null })
  expect(scopeStatus === '已回答' && scopeText.includes('冒泡排序')
    && scopeText.includes('归并排序') && scopeText.includes('拓展阅读'),
    '加入演示复习范围后，浏览器里真实问题由课程资料回答')
  expect(!!scopeRef, '回答引用了演示 PDF 第 3 页')
  const [scopeResp] = await Promise.all([
    page.waitForResponse((r) => /\/api\/sources\/\d+$/.test(r.url())),
    page.locator(`.cite-link[data-source-id="${scopeRef.source_id}"]`).first().click(),
  ])
  const scopeBody = await scopeResp.json()
  await page.locator('.source-panel .pdf-actions button').waitFor()
  const pdfButton = await page.locator('.source-panel .pdf-actions button').innerText()
  const [scopePopup] = await Promise.all([
    page.waitForEvent('popup'),
    page.locator('.source-panel .pdf-actions button').click(),
  ])
  await scopePopup.waitForURL(/#page=3/, { timeout: 15000 }).catch(() => {})
  const popupUrl = scopePopup.url()
  const pdfFile = await context.request.get(popupUrl.split('#')[0])
  record('scope_pdf_page3', { http_status: scopeResp.status(),
    citation_index: scopeBody.source.citation_index,
    pdf_page: scopeBody.source.pdf_page, pdf_url: scopeBody.source.pdf_url,
    pdf_button: pdfButton.trim(), popup_url: popupUrl,
    file_http_status: pdfFile.status(),
    pdf_magic: (await pdfFile.body()).subarray(0, 5).toString() === '%PDF-' })
  expect(scopeBody.source.pdf_available === true && scopeBody.source.pdf_page === 3,
    '来源抽屉返回 pdf_page=3')
  expect(pdfButton.includes('第 3 页') && popupUrl.includes('#page=3'),
    '点击引用按钮在新标签打开演示 PDF 第 3 页')
  expect(pdfFile.status() === 200, '打开的 PDF 是同源可读的真实文件')
  await scopePopup.close()
  await shot(page, '12d_demo_scope_page3.png')
  await page.locator('.source-panel .icon-btn').click()

  // 13. 404 Chinese error
  await page.goto(`${BASE}/chat/1/999999`, { waitUntil: 'domcontentloaded' })
  await page.locator('.error-banner').first().waitFor()
  const errText = await page.locator('.error-banner').first().innerText()
  record('not_found_error', { text: errText })
  expect(errText.includes('未找到该资源'), '404 给出中文提示')
  await shot(page, '13_404_chinese_error.png')

  // 14. narrow screen: sidebar drawer, adaptive reading column
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto(`${BASE}/chat/1/${convId}`, { waitUntil: 'domcontentloaded' })
  await page.locator('.bubble.assistant').first().waitFor()
  const narrow = await page.evaluate(() => ({
    bodyMinWidth: getComputedStyle(document.body).minWidth,
    innerWidth: innerWidth,
    docScrollWidth: document.documentElement.scrollWidth,
    messagesWidth: Math.round(document.querySelector('.messages').getBoundingClientRect().width),
    sidebarLeft: Math.round(document.querySelector('.conv-sidebar').getBoundingClientRect().left),
  }))
  record('narrow_layout', narrow)
  expect(narrow.bodyMinWidth === '0px' && narrow.docScrollWidth <= narrow.innerWidth + 1
    && narrow.messagesWidth <= narrow.innerWidth, '窄屏无 min-width:900px 且正文自适应无横向溢出')
  expect(narrow.sidebarLeft < 0, '窄屏历史栏默认抽屉化（隐藏）')
  await page.locator('.chat-head .sidebar-toggle').click()
  await page.locator('.sidebar-overlay').waitFor()
  // CSS slide-in takes ~200ms; wait for the real layout instead of sampling mid-transition.
  await page.waitForFunction(() => {
    const el = document.querySelector('.conv-sidebar')
    return el && Math.round(el.getBoundingClientRect().left) >= 0
  }, null, { timeout: 5000 })
  expect(true, '窄屏可展开历史抽屉')
  await shot(page, '15_narrow.png')
  await page.locator('.sidebar-overlay').click({ position: { x: 340, y: 500 } })

  // 15. wide screen: collapsible sidebar
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.waitForTimeout(300)
  const wideBefore = await page.locator('.conv-sidebar').evaluate((e) => Math.round(e.getBoundingClientRect().width))
  await page.locator('.chat-head .sidebar-toggle').click()
  await page.waitForTimeout(320)
  const wideCollapsed = await page.locator('.conv-sidebar').evaluate((e) => Math.round(e.getBoundingClientRect().width))
  record('sidebar_collapse', { before: wideBefore, collapsed: wideCollapsed })
  expect(wideBefore === 248 && wideCollapsed === 0, '宽屏历史栏 248px 且可折叠')
  await shot(page, '16_collapsed_sidebar.png')
  await page.locator('.chat-head .sidebar-toggle').click()

  // 16. logout + expired-session jump
  await page.locator('.topbar-right .btn').click()
  await page.waitForFunction(() => location.pathname === '/login')
  await page.goto(`${BASE}/courses`, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => location.pathname === '/login')
  record('logout_and_expired_session', { url: page.url(),
    expired_notice: await page.locator('.login-expired').count() })
  expect(page.url().includes('/login') && await page.locator('.login-expired').count() === 1,
    '登出/会话过期后跳转登录页并给出中文提示')
  await shot(page, '14_logout_login.png')

  // 16b. a REAL 401 (expired cookie) jumps back to login
  await page.fill('#username', QA_USER)
  await page.fill('#password', PASSWORD)
  await page.click('button[type=submit]')
  await page.waitForFunction(() => location.pathname === '/courses')
  await page.goto(`${BASE}/chat/1/${convId}`, { waitUntil: 'domcontentloaded' })
  await page.locator('.chat-head').waitFor()
  await context.clearCookies()
  await page.locator('.chat-head-actions .btn').click()
  await page.waitForFunction(() => location.pathname === '/login', null, { timeout: 15000 })
  record('real_401_jump', { url: page.url(), trigger: 'GET /conversations after cookie cleared' })
  expect(page.url().includes('/login'), '真实 401 自动跳回登录页')

  // 17. showcase account untouched + backend docs unchanged
  const demoCtx = await browser.newContext()
  const demoLogin = await demoCtx.request.post(`${BASE}/api/auth/login`,
    { data: { username: 'gate2_demo', password: DEMO_PASSWORD } })
  const demoList = await (await demoCtx.request.get(`${BASE}/api/conversations`)).json()
  record('demo_account_clean', { login: demoLogin.status(),
    count: demoList.conversations.length,
    titles: demoList.conversations.map((c) => c.title) })
  expect(demoLogin.status() === 200 && demoList.conversations.length === 3
    && new Set(demoList.conversations.map((c) => c.title)).size === 3,
    '演示账号保持 3 条不重复的干净历史，未被 E2E 污染')
  await demoCtx.close()
  const apiDocs = await context.request.get('http://127.0.0.1:8000/openapi.json')
  record('backend_docs', { http_status: apiDocs.status(),
    paths: Object.keys((await apiDocs.json()).paths || {}).length })

  // 18. screenshot integrity: no three identical hashes used as feedback proof
  const keyShots = ['09_followup_codeblock.png', '10_feedback_selected.png', '11_after_refresh.png']
  const keyHashes = await Promise.all(keyShots.map(sha))
  record('screenshot_hashes', { total: Object.keys(hashes).length,
    distinct: new Set(Object.values(hashes)).size,
    feedback_triplet: keyShots.map((n, i) => ({ file: n, sha256: keyHashes[i] })) })
  expect(new Set(keyHashes).size === 3, '追问/反馈选中/刷新后三张截图哈希互不相同')
  expect(new Set(Object.values(hashes)).size === Object.keys(hashes).length,
    '所有真实截图哈希均不重复')
} catch (err) {
  failure = String(err && err.stack ? err.stack : err)
  record('failure', { message: failure })
  await page.screenshot({ path: resolve(SHOTS, '99_failure.png') }).catch(() => {})
} finally {
  await browser.close()
  const evidence = {
    gate: 3, kind: 'ui-revamp-real-browser-e2e', base_url: BASE, chrome: CHROME,
    account: QA_USER, showcase_account_untouched: 'gate2_demo',
    steps: records.length, assertions_passed: assertions.length,
    assertions, records, failure,
    screenshots: records.filter((r) => r.step === 'screenshot').map((r) => ({
      file: r.file, sha256: r.sha256 })),
    screenshot_hashes: hashes,
  }
  writeFileSync(resolve(ROOT, 'logs/gate3_ui_evidence.json'), JSON.stringify(evidence, null, 2), 'utf8')
  writeFileSync(resolve(ROOT, 'logs/gate3_ui_e2e.log'), lines.join('\n') + '\n', 'utf8')
  console.log(`RESULT failure=${failure ? 'YES' : 'NO'} steps=${records.length} assertions=${assertions.length}`)
  if (failure) process.exitCode = 1
}
