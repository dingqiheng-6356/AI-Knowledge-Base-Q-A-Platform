/** Safe Markdown rendering for assistant answers.
 *
 *  Pipeline (model output is NEVER passed to v-html unsanitized):
 *    text -> markdown-it (html:false) -> DOMPurify.sanitize (tag/attr allow-list)
 *         -> DOM enhancement in an inert DOMParser document
 *              * [n] in plain text becomes a <button class="cite-link">
 *                carrying the real message_sources.source_id
 *              * <pre> receives a header bar with a copy button
 *         -> sanitized+enhanced HTML string for v-html
 *
 *  Citations are only looked up in TEXT nodes whose ancestors are not
 *  code/pre/a/button, so [n] inside fenced or inline code stays literal.
 */
import MarkdownIt from 'markdown-it'
import DOMPurify from 'dompurify'
import type { SourceRef } from '../api/types'

const md = new MarkdownIt({
  html: false,       // raw HTML in model output is never parsed as markup
  linkify: false,
  breaks: false,
  typographer: false,
})

const ALLOWED_TAGS = [
  'p', 'br', 'strong', 'em', 'del', 's', 'h1', 'h2', 'h3', 'h4',
  'ul', 'ol', 'li', 'blockquote', 'table', 'thead', 'tbody', 'tr',
  'th', 'td', 'code', 'pre', 'hr', 'span',
]
const ALLOWED_ATTR = ['class'] // markdown-it only emits class="language-*" on <code>

const CITATION = /\[(\d{1,3})\]/g

export function renderAnswer(text: string, sources: SourceRef[]): string {
  try {
    const rendered = md.render(text)
    const clean = DOMPurify.sanitize(rendered, {
      ALLOWED_TAGS,
      ALLOWED_ATTR,
      ALLOW_DATA_ATTR: false,
      ALLOW_ARIA_ATTR: false,
      RETURN_DOM: false,
    }) as string

    const parsed = new DOMParser().parseFromString(`<div id="answer-root">${clean}</div>`, 'text/html')
    const root = parsed.body.firstElementChild as HTMLElement | null
    if (!root) return ''

    // citation index -> real message_sources.id (unchanged source_id logic)
    const byIndex = new Map<number, number>()
    for (const ref of sources) byIndex.set(ref.id, ref.source_id)

    const walker = parsed.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    const textNodes: Text[] = []
    while (walker.nextNode()) textNodes.push(walker.currentNode as Text)

    for (const node of textNodes) {
      const parent = node.parentElement
      if (!parent || parent.closest('code, pre, a, button')) continue
      const value = node.nodeValue || ''
      CITATION.lastIndex = 0
      if (!CITATION.test(value)) continue
      CITATION.lastIndex = 0

      const frag = parsed.createDocumentFragment()
      let cursor = 0
      let match: RegExpExecArray | null
      while ((match = CITATION.exec(value)) !== null) {
        if (match.index > cursor) frag.appendChild(parsed.createTextNode(value.slice(cursor, match.index)))
        const index = Number(match[1])
        const sourceId = byIndex.get(index)
        if (sourceId !== undefined) {
          const btn = parsed.createElement('button')
          btn.type = 'button'
          btn.className = 'cite-link'
          btn.dataset.sourceId = String(sourceId)
          btn.dataset.citeIndex = String(index)
          btn.title = `查看引用 [${index}] 的来源`
          btn.setAttribute('aria-label', `查看引用 ${index} 的来源`)
          btn.textContent = `[${index}]`
          frag.appendChild(btn)
        } else {
          frag.appendChild(parsed.createTextNode(match[0]))
        }
        cursor = match.index + match[0].length
      }
      if (cursor < value.length) frag.appendChild(parsed.createTextNode(value.slice(cursor)))
      node.parentNode?.replaceChild(frag, node)
    }

    // Fenced code: monospace pre + header with language label and copy button.
    for (const pre of Array.from(root.querySelectorAll('pre'))) {
      const code = pre.querySelector('code')
      const langMatch = /language-([\w.+-]+)/.exec(code?.className || '')
      const wrapper = parsed.createElement('div')
      wrapper.className = 'code-block'
      const bar = parsed.createElement('div')
      bar.className = 'code-bar'
      const label = parsed.createElement('span')
      label.className = 'code-lang'
      label.textContent = langMatch ? langMatch[1] : 'text'
      const copy = parsed.createElement('button')
      copy.type = 'button'
      copy.className = 'copy-code'
      copy.title = '复制代码'
      copy.setAttribute('aria-label', '复制代码')
      copy.textContent = '复制'
      bar.appendChild(label)
      bar.appendChild(copy)
      pre.parentNode?.insertBefore(wrapper, pre)
      wrapper.appendChild(bar)
      wrapper.appendChild(pre)
    }
    return root.innerHTML
  } catch {
    // Last-resort plain text, still sanitized.
    return DOMPurify.sanitize(`<p>${text}</p>`, { ALLOWED_TAGS: ['p'], ALLOWED_ATTR: [] }) as string
  }
}
