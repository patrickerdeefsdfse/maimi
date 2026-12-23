import { localAdvice } from '../maimi/company-model-advice.mjs'

/** Only project failure rows owned by RC.4. User chat text is never parsed. */
export function employeeFailureText(raw: string): string {
  const match = /^([45]\d\d):\s*(\{.*\})$/s.exec(raw.trim())
  if (!match) return raw
  const fallback = match[1] === '429' ? '请求过于频繁，请稍后重试。'
    : match[1][0] === '5' ? '模型服务暂时不可用，请稍后重试。' : '请求未完成，请检查输入或联系公司 IT。'
  if (match[2].length > 4096) return fallback
  try {
    const result = JSON.parse(match[2])
    const error = result?.error ?? result
    if (typeof error?.code === 'string' && Object.hasOwn(localAdvice, error.code)) {
      return localAdvice[error.code as keyof typeof localAdvice]
    }
    // Only display short, plain-language messages from the company bridge.
    if (['PAYLOAD_TOO_LARGE','RATE_LIMIT','EMPTY_RESPONSE','COMPANY_MODEL_REQUEST_FAILED'].includes(error?.code) &&
        typeof error.message === 'string' && /^[\u4e00-\u9fff0-9，。！？、（） IT]{1,150}$/u.test(error.message)) return error.message
  } catch { /* Raw diagnostic bodies do not belong in the conversation. */ }
  return fallback
}

export function installCompanyChatFailures(): void {
  const rowSelector = '[role="status"][class$="_turnErrorRow"]'
  // React owns the original text. Project the friendly text and disclosure as
  // siblings, so updates to either field still reach React's original nodes.
  type Projection = { source: Element; text: string; copy: HTMLElement }
  const projections = { message: new WeakMap<Element, Projection>(), code: new WeakMap<Element, Projection>() }
  function project(row: Element, source: Element | null, text: string, kind: 'message' | 'code'): void {
    const previous = projections[kind].get(row)
    if (previous && previous.source === source && previous.text === text &&
        previous.copy.previousElementSibling === source) return
    if (previous) {
      previous.source.removeAttribute('data-maimi-original')
      previous.copy.remove()
      projections[kind].delete(row)
    }
    if (!source || !text) return
    const copy = document.createElement(kind === 'message' ? 'span' : 'details')
    copy.dataset.maimiProjection = kind
    if (kind === 'code') {
      const summary = document.createElement('summary')
      summary.textContent = '错误详情'
      copy.append(summary)
    }
    copy.append(document.createTextNode(text))
    source.after(copy)
    source.setAttribute('data-maimi-original', '')
    projections[kind].set(row, { source, text, copy })
  }
  function update(row: Element): void {
    const message = row.querySelector('[class$="_turnErrorMessage"]')
    const text = message?.firstChild?.nodeType === Node.TEXT_NODE && message.childNodes.length === 1 ? message.textContent ?? '' : ''
    const display = employeeFailureText(text)
    project(row, message, display !== text ? display : '', 'message')
    const code = row.querySelector('code[class$="_turnErrorCode"]')
    const technical = code?.textContent ?? ''
    project(row, code, /^[A-Z][A-Z_0-9-]{1,65}$/.test(technical) ? technical : '', 'code')
  }
  function observe(): void {
    document.querySelectorAll(rowSelector).forEach(update)
    const observer = new MutationObserver(records => {
      const rows = new Set<Element>()
      for (const record of records) {
        const parent = record.target instanceof Element ? record.target : record.target.parentElement
        const row = parent?.closest(rowSelector)
        if (row) rows.add(row)
        for (const node of record.addedNodes) {
          if (!(node instanceof Element)) continue
          if (node.matches(rowSelector)) rows.add(node)
          else if (node.childElementCount) node.querySelectorAll(rowSelector).forEach(child => rows.add(child))
        }
      }
      rows.forEach(update)
    })
    observer.observe(document.body, {subtree:true,childList:true,characterData:true})
    window.addEventListener('unload', () => observer.disconnect(), {once:true})
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', observe, {once:true})
  else observe()
}
