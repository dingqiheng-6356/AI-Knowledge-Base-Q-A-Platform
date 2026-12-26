/** Gate 6 batch A: real-Chrome acceptance for A1 anchors, A2 streaming, A3 topics.
 *
 *  Runs against the REAL Vite dev server (same-origin /api proxy), the REAL
 *  FastAPI backend, the REAL PostgreSQL rows and the REAL Chrome PDF viewer.
 *  Passwords come from the local .env, are typed into the login form and are
 *  never printed, logged or stored in any evidence file.
 *
 *  A1: message 572 [4] -> highlighted insertion-sort original + PDF 217/348;
 *      another citation on the SAME chunk 256 about bubble sort -> its own span.
 *  A2: text appears BEFORE the final event; no invalid citation / marker flash.
 *  A3: deterministic topic groups + time-mode switch.
 */
import { chromium } from 'playwright-core'
import { readFileSync, mkdirSync, writeFileSync, rmSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const HERE = dirname(fileURLToPath(import.meta.url))
const ROOT = resolve(HERE, '../..')
const SHOTS = resolve(ROOT, 'logs/gate6_browser_screenshots')
rmSync(SHOTS, { recursive: true, force: true })
mkdirSync(SHOTS, { recursive: true })

const BASE = process.env.GATE6_BASE_URL || 'http://127.0.0.1:5173'
const CHROME = process.env.GATE6_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const envText = readFileSync(resolve(ROOT, '.env'), 'utf8')
const envVal = (key) => new RegExp(`^${key}=(.*)$`, 'm').exec(envText)?.[1]?.trim()
const QA_USER = envVal('GATE3_QA_USERNAME') || 'gate3_ui_qa'
const QA_PASSWORD = envVal('GATE3_QA_PASSWORD')
const DEMO_USER = 'gate2_demo'
const DEMO_PASSWORD = envVal('DEMO_STUDENT_PASSWORD')
if (!QA_PASSWORD || !DEMO_PASSWORD) throw new Error('QA/demo password missing from local .env')

const records = []
const assertions = []
const hashes = {}
function record(step, fields = {}) {
  const line = JSON.stringify({ step, ...fields })
  records.push(line)
  console.log(line)
}
function expect(ok, label, detail = undefined) {
  if (!ok) throw new Error(`ASSERTION FAILED: ${label}${detail === undefined ? '' : ` :: ${JSON.stringify(detail)}`}`)
  assertions.push(label)
  record('assertion', { label, passed: true })
}
async function shot(target, name) {
  const path = resolve(SHOTS, name)
  await target.screenshot({ path })
  const sha256 = createHash('sha256').update(readFileSync(path)).digest('hex')
  hashes[name] = sha256
  record('screenshot', { file: `logs/gate6_browser_screenshots/${name}`, sha256,
    url: typeof target.url === 'function' ? target.url() : undefined })
  return sha256
}

const browser = await chromium.launch({
  executablePath: CHROME,
  headless: false,
  args: ['--no-first-run', '--no-default-browser-check', '--disable-features=Translate'],
})
let failure = null
const evidence = {
  base: BASE, chrome: CHROME, started_at: new Date().toISOString(),
  accounts: { qa: QA_USER, demo: DEMO_USER, passwords_in_evidence: false },
  checks: {},
}

async function login(page, user, password) {
  await page.goto(`${BASE}/login`, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => location.pathname === '/login')
  await page.fill('#username', user)
  await page.fill('#password', password)
  await page.click('button[type=submit]')
  await page.waitForFunction(() => location.pathname === '/courses', null, { timeout: 30000 })
  await page.locator('.course-card').first().waitFor()
  record('login', { account: user, url: page.url() })
}

/** Wait for the drawer's 0.22s slide/fade AND the in-snippet auto-scroll to settle.
 *  A screenshot taken mid-animation looks like text ghosting; one taken before
 *  the scroll settles shows the wrong paragraph. Both must be avoided. */
async function settleDrawer(page, { requireScroll = true } = {}) {
  await page.waitForSelector('[data-role="anchor-hit"]', { timeout: 30000 })
  await page.evaluate(async () => {
    const panel = document.querySelector('.source-panel')
    await Promise.all((panel?.getAnimations() || []).map(a => a.finished.catch(() => {})))
  })
  await page.waitForTimeout(400)  // > 0.22s slide + 0.18s overlay fade
  let previous = null, stable = 0
  for (let i = 0; i < 40; i++) {
    const top = await page.evaluate(() =>
      document.querySelector('[data-role="source-snippet"]')?.scrollTop ?? 0)
    stable = top === previous ? stable + 1 : 0
    previous = top
    if (stable >= 3 && (!requireScroll || top > 0)) break
    await page.waitForTimeout(80)
  }
  expect(stable >= 3, '来源抽屉滚动已稳定后取证', { scrollTop: previous })
  if (requireScroll) expect(previous > 0, '抽屉已自动滚动到锚点（snippet_scroll_top>0）', { scrollTop: previous })
  return await page.evaluate(() => {
    const box = document.querySelector('[data-role="source-snippet"]')
    const hit = document.querySelector('[data-role="anchor-hit"]')
    const br = box.getBoundingClientRect(), hr = hit.getBoundingClientRect()
    return {
      snippet_scroll_top: box.scrollTop,
      snippet_scroll_height: box.scrollHeight,
      snippet_client_height: box.clientHeight,
      hit_top_in_box: Math.round(hr.top - br.top),
      hit_bottom_in_box: Math.round(hr.bottom - br.top),
      hit_visible_in_snippet: hr.top >= br.top && hr.bottom <= br.bottom,
      hit_text_head: (hit.textContent || '').slice(0, 50),
    }
  })
}

/** Install a MutationObserver so "text grows before final" is real DOM evidence. */
async function installStreamProbe(page) {
  await page.evaluate(() => {
    window.__g6obs?.disconnect()
    window.__g6 = { samples: [], citeDuringStream: 0, markerDuringStream: 0,
                    invalidDuringStream: 0 }
    const read = () => {
      const turn = document.querySelector('[data-stream-phase]')
      const box = document.querySelector('[data-role="stream-answer"]')
      if (!turn || !box) return
      const phase = turn.getAttribute('data-stream-phase') || ''
      const len = (box.textContent || '').length
      const last = window.__g6.samples[window.__g6.samples.length - 1]
      if (!last || last.len !== len || last.phase !== phase) {
        window.__g6.samples.push({ t: Date.now(), phase, len,
          deltas: Number(turn.getAttribute('data-stream-deltas') || 0) })
      }
      if (phase === 'streaming') {
        window.__g6.citeDuringStream += box.querySelectorAll('.cite-link').length
        if ((box.textContent || '').includes('INSUFFICIENT_EVIDENCE')) window.__g6.markerDuringStream += 1
        if (/\[(9\d|[1-9]\d\d)\]/.test(box.textContent || '')) window.__g6.invalidDuringStream += 1
      }
    }
    window.__g6obs = new MutationObserver(read)
    window.__g6obs.observe(document.body, { subtree: true, childList: true, characterData: true })
  })
}

async function ask(page, question, { awaitDeltas = true } = {}) {
  await installStreamProbe(page)
  await page.fill('.composer-input', question)
  await page.click('.send-btn')
  await page.waitForSelector('[data-stream-phase]', { timeout: 20000 })
  // Wait for several real deltas, then capture the page STILL generating.
  // A refusal is expected to emit NO student-facing deltas at all, so for it
  // we just sample a real mid-flight frame instead of waiting for delta count.
  if (awaitDeltas) {
    await page.waitForFunction(() =>
      Number(document.querySelector('[data-stream-phase]')?.getAttribute('data-stream-deltas') || 0) >= 8,
      null, { timeout: 120000 })
  } else {
    await page.waitForTimeout(1500)
  }
  const mid = await page.evaluate(() => ({
    phase: document.querySelector('[data-stream-phase]')?.getAttribute('data-stream-phase'),
    deltas: Number(document.querySelector('[data-stream-phase]')?.getAttribute('data-stream-deltas') || 0),
    ttft_ms: Number(document.querySelector('[data-stream-phase]')?.getAttribute('data-ttft-ms') || 0),
    visible_chars: (document.querySelector('[data-role="stream-answer"]')?.textContent || '').length,
    final_turn_present: !!document.querySelector('.status-completed'),
    samples: window.__g6.samples.slice(),
    citeDuringStream: window.__g6.citeDuringStream,
    markerDuringStream: window.__g6.markerDuringStream,
    invalidDuringStream: window.__g6.invalidDuringStream,
  }))
  const shotName = question.includes('量子') ? '05_refusal_mid.png' : '03_stream_mid.png'
  await shot(page, shotName)
  await page.waitForFunction(() => !document.querySelector('[data-stream-phase]'),
    null, { timeout: 180000 })
  const after = await page.evaluate(() => ({
    samples: window.__g6.samples.slice(),
    citeDuringStream: window.__g6.citeDuringStream,
    markerDuringStream: window.__g6.markerDuringStream,
    invalidDuringStream: window.__g6.invalidDuringStream,
    answer_chars: (document.querySelector('.turn:last-child .answer-text')?.textContent || '').length,
    cite_links: document.querySelectorAll('.turn:last-child .cite-link').length,
    status_pill: document.querySelector('.turn:last-child .status-pill')?.textContent?.trim(),
    page_text_has_marker: document.body.innerText.includes('INSUFFICIENT_EVIDENCE'),
  }))
  return { question, mid, after, mid_shot: `logs/gate6_browser_screenshots/${shotName}` }
}

try {
  // ---------------- A3 + A2: independent QA context ----------------
  const qa = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await qa.newPage()
  page.setDefaultTimeout(30000)
  await login(page, QA_USER, QA_PASSWORD)

  await page.goto(`${BASE}/chat/1/242`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.conv-group', { timeout: 30000 })
  const topicGroups = await page.$$eval('.conv-group', els => els.map(e => e.dataset.topicGroup))
  const canonical = ['排序算法', '树与遍历', '复杂度分析', '线性结构', '复习与考试', '课程资料使用', '其他']
  expect(topicGroups.every(g => canonical.includes(g)), '主题组标签全部来自约定的 7 组', topicGroups)
  expect(topicGroups.every((g, i) => i === 0 || canonical.indexOf(topicGroups[i - 1]) <= canonical.indexOf(g)),
    '主题组按约定顺序展示', topicGroups)
  const mapping = await page.evaluate(() => {
    const out = []
    let group = null
    for (const el of document.querySelector('.conv-list').children) {
      if (el.classList.contains('conv-group')) group = el.dataset.topicGroup
      else if (el.classList.contains('conv-item')) out.push({
        title: el.querySelector('.conv-title')?.textContent?.trim(),
        group, declared: el.dataset.topic,
        time: el.querySelector('.conv-time')?.textContent?.trim(),
      })
    }
    return out
  })
  const find = (needle) => mapping.filter(m => m.title?.includes(needle))
  const cases = [
    ['什么是插入排序', '排序算法'], ['冒泡排序的基本流程', '排序算法'],
    ['中序遍历是什么', '树与遍历'], ['前序、中序、后序遍历的共同点', '树与遍历'],
    ['期末复习重点是什么', '复习与考试'],
    ['TXT 资料能跳转到 PDF', '课程资料使用'],
    ['新对话', '其他'],
  ]
  const caseResults = cases.map(([needle, expected]) => {
    const hits = find(needle)
    return { needle, expected, count: hits.length,
      groups: [...new Set(hits.map(h => h.group))],
      declared: [...new Set(hits.map(h => h.declared))] }
  })
  for (const r of caseResults) {
    expect(r.count > 0, `历史中存在「${r.needle}」对话`, r)
    expect(r.groups.length === 1 && r.groups[0] === r.expected,
      `「${r.needle}」归入「${r.expected}」`, r)
    expect(r.declared.length === 1 && r.declared[0] === r.expected,
      `「${r.needle}」的 data-topic 与所在组一致`, r)
  }
  const groupCounts = await page.$$eval('.conv-group', els => els.map(e => ({
    label: e.dataset.topicGroup, count: Number(e.querySelector('.group-count')?.textContent || 0) })))
  const counted = await page.evaluate(() => {
    const out = {}
    let g = null
    for (const el of document.querySelector('.conv-list').children) {
      if (el.classList.contains('conv-group')) g = el.dataset.topicGroup
      else if (el.classList.contains('conv-item')) out[g] = (out[g] || 0) + 1
    }
    return out
  })
  expect(groupCounts.every(g => g.count === counted[g.label]), '每组计数与实际条目数一致', groupCounts)
  // within a group the input order is updated_at DESC; compare rendered times
  const timeOrder = await page.evaluate(() => {
    const groups = {}; let g = null
    for (const el of document.querySelector('.conv-list').children) {
      if (el.classList.contains('conv-group')) { g = el.dataset.topicGroup; groups[g] = [] }
      else if (el.classList.contains('conv-item')) groups[g].push(el.querySelector('.conv-time')?.textContent?.trim())
    }
    return Object.fromEntries(Object.entries(groups).map(([k, v]) => [k,
      v.every((t, i) => i === 0 || new Date(v[i - 1]).getTime() >= new Date(t).getTime())]))
  })
  expect(Object.values(timeOrder).every(Boolean), '组内按时间倒序展示', timeOrder)
  await shot(page, '01_topics.png')
  await page.click('[data-mode="time"]')
  const timeGroups = await page.$$eval('.conv-group', els => els.map(e => e.dataset.topicGroup))
  expect(timeGroups.every(g => ['今天', '更早'].includes(g)) && timeGroups.length > 0,
    '可切换到按时间查看', timeGroups)
  await shot(page, '02_topics_time.png')
  await page.click('[data-mode="topic"]')
  expect((await page.$$eval('.conv-group', els => els.map(e => e.dataset.topicGroup)))[0] === topicGroups[0],
    '可切回按主题查看')
  evidence.checks.a3 = { topicGroups, caseResults, groupCounts, timeOrder, timeGroups,
    screenshots: ['01_topics.png', '02_topics_time.png'] }
  record('a3_topics', evidence.checks.a3)

  // A1 second half: another citation on the SAME chunk 256 about bubble sort.
  await page.goto(`${BASE}/chat/1/243`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('.cite-link', { timeout: 30000 })
  const bubbleLink = page.locator('.cite-link[data-source-id="752"]').first()
  expect(await bubbleLink.count() === 1, '消息 580 的 [4] 可点击（source 752）')
  await bubbleLink.click()
  const bubbleScroll = await settleDrawer(page)
  expect(bubbleScroll.hit_visible_in_snippet,
    'source 752 的 UI 真的滚到冒泡段（高亮片段完整落在可见窗口内）', bubbleScroll)
  expect(bubbleScroll.hit_text_head.includes('时间复杂度') || bubbleScroll.hit_text_head.includes('冒泡'),
    '可见窗口顶部附近的锚点是冒泡段而非插入排序段', bubbleScroll)
  const bubble = await page.evaluate(() => ({
    index: document.querySelector('.source-index')?.textContent?.trim(),
    hit: document.querySelector('[data-role="anchor-hit"]')?.textContent || '',
    anchorPage: document.querySelector('.anchor-page')?.textContent?.trim(),
    snippetTail: (document.querySelector('[data-role="source-snippet"]')?.textContent || '').slice(-90),
    pdfButton: document.querySelector('.pdf-actions .btn')?.textContent?.trim(),
    hint: document.querySelector('[data-role="anchor-page-hint"]')?.textContent?.trim(),
  }))
  expect(bubble.hit.includes('冒泡') && bubble.hit.includes('flag 优化'),
    '同 chunk 的冒泡引用高亮冒泡原文而非插入排序', bubble)
  expect(!bubble.hit.includes('插入排序（insertion sort）'),
    '冒泡引用高亮不误定位到插入排序段落', bubble)
  expect(bubble.anchorPage?.includes('217'), '冒泡引用给出真实物理页', bubble)
  expect((bubble.snippetTail || '').includes('插入排序'), '其他原文作为上下文保留', bubble)
  await shot(page, '06_bubble_anchor.png')
  await shot(page.locator('[data-role="source-snippet"]'), '06b_bubble_snippet_crop.png')
  evidence.checks.a1_same_chunk_bubble = { ...bubble, scroll_check: bubbleScroll,
    screenshots: ['06_bubble_anchor.png', '06b_bubble_snippet_crop.png'] }
  record('a1_same_chunk_bubble', evidence.checks.a1_same_chunk_bubble)
  await page.click('[aria-label="关闭来源面板"]')

  // A2: a new conversation, real question, observe DOM growth BEFORE final.
  await page.click('.new-conv')
  await page.waitForFunction(() => /\/chat\/1\/\d+/.test(location.pathname), null, { timeout: 30000 })
  await page.waitForSelector('.composer-input:not([disabled])')
  const stream = await ask(page, '什么是插入排序')
  expect(stream.mid.phase === 'streaming', '收到 final 之前已处于 streaming 阶段', stream.mid)
  expect(stream.mid.deltas >= 8 && stream.mid.visible_chars > 0,
    '生成完成前页面上已出现回答文本', stream.mid)
  const growing = stream.after.samples.filter(s => s.phase === 'streaming')
  expect(stream.mid.samples.length > 0 && stream.mid.samples.every(s => s.phase === 'streaming'),
    '中途抓到的 DOM 变化全部发生在 final 之前', stream.mid.samples)
  expect(new Set(growing.map(s => s.len)).size >= 3,
    '回答文本在生成期间多次增长（真流式，非打字机伪装）', growing.slice(0, 12))
  expect(stream.mid.ttft_ms > 0, '记录了真实首字时间 TTFT', stream.mid)
  expect(stream.after.citeDuringStream === 0,
    '流式期间失效引用不会变成可点击引用', stream.after)
  expect(stream.after.invalidDuringStream === 0, '流式期间未出现无效大编号引用', stream.after)
  expect(stream.after.markerDuringStream === 0, '正常回答不闪内部标记', stream.after)
  expect(stream.after.cite_links > 0 && stream.after.status_pill === '已回答',
    'final 之后以清洗文本与真实来源重渲染', stream.after)
  await shot(page, '04_stream_final.png')
  evidence.checks.a2_stream = { ...stream, growing_samples: growing.length,
    screenshots: [stream.mid_shot, 'logs/gate6_browser_screenshots/04_stream_final.png'] }
  record('a2_stream', evidence.checks.a2_stream)

  // A2 refusal: internal marker must never flash, fixed refusal shown.
  // Use a FRESH conversation so the follow-up rewrite cannot legitimately
  // return AMBIGUOUS (needs_clarification) instead of an evidence refusal.
  const beforeConv = await page.evaluate(() => location.pathname)
  await page.click('.new-conv')
  await page.waitForFunction((prev) => location.pathname !== prev, beforeConv, { timeout: 30000 })
  await page.waitForSelector('.composer-input:not([disabled])')
  const refusal = await ask(page, '量子计算在本课程资料里是怎么定义的？', { awaitDeltas: false })
  expect(refusal.after.markerDuringStream === 0 && refusal.after.page_text_has_marker === false,
    '拒答过程中 INSUFFICIENT_EVIDENCE 标记不闪给学生', refusal.after)
  expect(refusal.mid.samples.filter(s => s.phase === 'streaming').length === 0,
    '拒答轮没有伪装的逐字文本', refusal.mid.samples)
  expect(refusal.after.status_pill === '资料不足', '拒答轮显示为资料不足', refusal.after)
  await shot(page, '07_refusal_final.png')
  evidence.checks.a2_refusal = { ...refusal,
    screenshots: [refusal.mid_shot, 'logs/gate6_browser_screenshots/07_refusal_final.png'] }
  record('a2_refusal', evidence.checks.a2_refusal)
  await qa.close()

  // ---------------- A1 real case: demo account, message 572 [4] ----------------
  const demo = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const dpage = await demo.newPage()
  dpage.setDefaultTimeout(30000)
  await login(dpage, DEMO_USER, DEMO_PASSWORD)
  await dpage.goto(`${BASE}/chat/1/241`, { waitUntil: 'domcontentloaded' })
  await dpage.waitForSelector('.cite-link', { timeout: 30000 })
  const turns = await dpage.$$eval('.turn', els => els.map((e, i) => ({
    i, user: e.querySelector('.user-text')?.textContent?.trim(),
    links: [...e.querySelectorAll('.cite-link')].map(b => ({ id: b.dataset.sourceId,
      index: b.dataset.citeIndex })) })))
  const target = turns.find(t => t.user === '举几个例子')
  expect(!!target && target.links.some(l => l.id === '739'),
    '对话 241「举几个例子」一轮含 source 739 的 [4]', turns)
  record('a1_target_turn', target)
  await dpage.locator('.cite-link[data-source-id="739"]').first().click()
  const anchorScroll = await settleDrawer(dpage)
  expect(anchorScroll.hit_visible_in_snippet,
    '消息 572 [4] 的插入排序锚点滚动后完整可见（无半透明重影）', anchorScroll)
  const anchor = await dpage.evaluate(() => {
    const box = document.querySelector('[data-role="source-snippet"]')
    return {
      index: document.querySelector('.source-index')?.textContent?.trim(),
      hit: document.querySelector('[data-role="anchor-hit"]')?.textContent || '',
      anchorPage: document.querySelector('.anchor-page')?.textContent?.trim(),
      snippet_scroll_top: box?.scrollTop,
      snippet_scroll_height: box?.scrollHeight,
      snippet_client_height: box?.clientHeight,
      snippet_chars: (box?.textContent || '').length,
      snippet_has_bubble_code: (box?.textContent || '').includes('冒泡排序（标志优化）'),
      snippet_has_insertion: (box?.textContent || '').includes('插入排序（insertion sort）'),
      pdfButton: document.querySelector('.pdf-actions .btn')?.textContent?.trim(),
      hint: document.querySelector('[data-role="anchor-page-hint"]')?.textContent?.trim(),
      pageJumps: [...document.querySelectorAll('.page-jump')].map(b => b.textContent.trim()),
    }
  })
  expect(anchor.index === '[4]', '来源抽屉对应 [4]', anchor)
  expect(anchor.hit.includes('插入排序（insertion sort）') && anchor.hit.includes('基准元素'),
    '直接高亮「插入排序（insertion sort）…基准元素…」原文', anchor)
  expect(anchor.anchorPage?.includes('217'), '引用定位为物理第 217 页', anchor)
  expect(Number(anchor.snippet_scroll_top) > 0,
    '抽屉打开后已滚动到锚点（不是停在片段开头）', anchor)
  expect(anchor.snippet_has_bubble_code && anchor.snippet_has_insertion,
    '冒泡/插入两侧原文都作为上下文保留，未删除引用', anchor)
  expect(anchor.pdfButton?.includes('217'), 'PDF 按钮指向第 217 页', anchor)
  await shot(dpage, '08_demo_anchor_217.png')
  evidence.checks.a1_demo_anchor_scroll = { ...anchorScroll,
    screenshot: '08_demo_anchor_217.png', drawer_animation_waited: true }
  record('a1_anchor', { ...anchor, scroll_check: anchorScroll })

  const [popup] = await Promise.all([
    demo.waitForEvent('page'),
    dpage.click('.pdf-actions .btn'),
  ])
  await popup.waitForLoadState('domcontentloaded')
  await popup.waitForTimeout(3000)
  const pdfUrl = popup.url()
  expect(pdfUrl.includes('/api/sources/739/file') && pdfUrl.endsWith('#page=217'),
    '新标签打开该引用自己版本的 PDF 并定位 #page=217', pdfUrl)
  const indicator = await popup.evaluate(() => {
    const nodes = [...document.querySelectorAll('*')]
      .filter(e => e.shadowRoot)
      .flatMap(e => [...e.shadowRoot.querySelectorAll('input, span, div')])
    const hit = nodes.find(e => /pageIndicator|pageNumber/i.test(`${e.id} ${e.className}`))
    return { tag: hit?.tagName, id: hit?.id, value: hit?.value, text: hit?.textContent?.trim() }
  }).catch(() => null)
  await shot(popup, '09_pdf_217_of_348.png')
  evidence.checks.a1_pdf = { url: pdfUrl, indicator,
    screenshot: 'logs/gate6_browser_screenshots/09_pdf_217_of_348.png',
    pdf_total_pages_verified_offline: 348 }
  record('a1_pdf', evidence.checks.a1_pdf)
  await demo.close()
} catch (err) {
  failure = { message: String(err?.message || err), stack: String(err?.stack || '').slice(0, 2000) }
  record('failure', failure)
} finally {
  await browser.close()
  evidence.finished_at = new Date().toISOString()
  evidence.assertions = assertions
  evidence.screenshot_sha256 = hashes
  evidence.failure = failure
  evidence.ok = failure === null
  const json = resolve(ROOT, 'logs/gate6_browser_evidence.json')
  writeFileSync(json, JSON.stringify(evidence, null, 2) + '\n', 'utf8')
  writeFileSync(resolve(ROOT, 'logs/gate6_browser_e2e.log'), records.join('\n') + '\n', 'utf8')
  console.log(`GATE6_BROWSER_E2E ${evidence.ok ? 'PASS' : 'FAIL'} assertions=${assertions.length} evidence=${json}`)
  if (failure) process.exitCode = 1
}
