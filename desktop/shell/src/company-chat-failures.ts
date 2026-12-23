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
    // Only display short, plain-language messages from the company bridge.
    if (['PAYLOAD_TOO_LARGE','RATE_LIMIT','EMPTY_RESPONSE','COMPANY_MODEL_REQUEST_FAILED'].includes(error?.code) &&
        typeof error.message === 'string' && /^[\u4e00-\u9fff0-9，。！？、（） IT]{1,150}$/u.test(error.message)) return error.message
  } catch { /* Raw diagnostic bodies do not belong in the conversation. */ }
  return fallback
}

export function installCompanyChatFailures(): void {
  const rowSelector = '[role="status"][class$="_turnErrorRow"]'
  function update(row: Element): void {
    const message = row.querySelector('[class$="_turnErrorMessage"]')
    if (message && message.childNodes.length === 1 && message.firstChild?.nodeType === Node.TEXT_NODE) {
      const text = message.textContent ?? ''
      const display = employeeFailureText(text)
      if (display !== text) message.firstChild.nodeValue = display
    }
    const code = row.querySelector('code[class$="_turnErrorCode"]')
    if (!code || code.children.length || !/^[A-Z][A-Z_0-9-]{1,65}$/.test(code.textContent ?? '')) return
    const details = document.createElement('details')
    const summary = document.createElement('summary')
    summary.textContent = '错误详情'
    details.append(summary, document.createTextNode(code.textContent ?? ''))
    code.replaceChildren(details)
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
