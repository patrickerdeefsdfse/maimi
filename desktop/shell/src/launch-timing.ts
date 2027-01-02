// Cumulative main-process timings for the local environment check. No app,
// account, network or document data is captured or sent to the gateway.
const stages = {
  login: '登录页加载', verified: '身份确认', profile: '工作区配置',
  host: '本机服务', document: '主页面加载',
} as const

export function beginDesktopLaunch(retry = false, now: () => number = () => performance.now()) {
  const started = now()
  const seen = new Map<keyof typeof stages, number>()
  let stopped = false
  return {
    mark(stage: keyof typeof stages) {
      if (stopped || seen.has(stage)) return
      seen.set(stage, Math.max(0, Math.round(now() - started)))
      if (stage === 'document') stopped = true
    },
    stop() { stopped = true },
    summary() {
      if (!seen.size) return ''
      const parts = Array.from(seen, ([name, ms]) => stages[name] + ' ' + ms + ' ms')
      return (retry ? '重新进入' : '桌面启动') + '（累计，含登录操作） · ' + parts.join(' · ')
    },
  }
}
