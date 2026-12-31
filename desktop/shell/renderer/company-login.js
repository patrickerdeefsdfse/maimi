const entry = window.maimiEntry;
const element = (id) => document.getElementById(id);
const dialog = element('confirmation');
const phase = new URL(location.href).searchParams.get('state');
const retry = element('retry');
const switchAccount = element('switch-account');
const workspaceSteps = {
  'workspace-modules': '正在载入运行组件，首次启动可能需要几分钟。',
  'workspace-profile': '正在准备你的工作区配置。',
  'workspace-plugins': '正在加载插件与会话。',
  'workspace-services': '正在准备企业工具。',
  'workspace-desktop': '正在连接本地工作区。',
};
let catalogId;
const catalogMessages = {
  empty: ['当前账号暂无可用模型', '请联系公司管理员确认模型授权。开通后可直接重新获取，也可以切换账号。'],
  denied: ['当前账号没有模型访问权限', '请联系公司管理员确认访问权限，或切换到已获授权的账号。'],
  unavailable: ['暂时无法获取模型列表', '公司登录已完成。请检查网络连接或稍后重新获取模型，无需再次登录。'],
};
if (phase === 'workspace-timeout' || phase === 'workspace-failed') {
  const timedOut = phase === 'workspace-timeout';
  element('title').textContent = timedOut ? '工作区启动超时' : '工作区启动失败';
  element('detail').textContent = timedOut
    ? '本次启动已停止。请关闭暂时不用的程序后重试。若多次超时，请联系公司 IT。'
    : '本机服务未能启动。请重试。若再次失败，请通过应用菜单打开自检，并将结果交给公司 IT。';
  retry.textContent = '重新启动工作区';
  retry.hidden = false;
}
if (phase === 'expired') {
  element('title').textContent = '公司登录已过期';
  element('detail').textContent = '请重新登录，继续使用你的工作区。';
  retry.hidden = false;
}
if (phase === 'unavailable' || phase === 'cancelled') {
  element('title').textContent = phase === 'cancelled' ? '已取消登录' : '暂时无法连接公司登录';
  element('detail').textContent = phase === 'cancelled'
    ? '准备好后，可在这里重新打开公司登录页。'
    : '请重新登录。如果浏览器能打开麦米但这里仍失败，请将此页面交给 IT 核查客户端网络和代理设置。 (L0)';
  retry.hidden = false;
}

const loginIssues = new Map([
  ['history-space', ['本机空间不足', '需要额外空间来保留原有会话。请在用户目录所在磁盘释放空间后重试，不要删除麦米目录。 (H1)']],
  ['history-schedule', ['请先核对自动化任务', '上次任务的执行状态尚未确认。为避免重复执行，工作区已暂停启动。请联系 IT 核对记录，不要切换旧版重跑。 (H2)']],
  ['history-access', ['无法访问本机历史记录', '请关闭其他麦米窗口后重试。如仍失败，请联系 IT 核对文件占用及访问权限。 (H3)']],
  ['history-check', ['暂时无法载入历史记录', '请退出其他麦米进程后重试。如仍失败，请保留原有文件，联系 IT 核对历史记录。 (H4)']],
  ['login-proxy', ['公司代理连接失败', '请核对 Windows 网络代理和公司网络连接。若浏览器可用，请将此页面交给 IT 检查客户端代理。  (L1)']],
  ['login-tls', ['无法验证登录证书', '请核对电脑日期和时间。若时间正确，请联系 IT 核对公司证书。  (L2)']],
  ['login-dns', ['找不到公司登录地址', '请连接公司网络后重试。若浏览器可用，请联系 IT 核对域名解析。  (L3)']],
  ['login-timeout', ['公司登录连接超时', '请稍后重试。如持续超时，请联系 IT 检查客户端连接。  (L4)']],
  ['login-storage', ['无法保存本机登录信息', '请检查磁盘空间和个人目录写入权限。若仍有问题，请联系 IT。  (L5)']],
  ['login-limit', ['登录请求过于频繁', '请稍等片刻再登录。  (L6)']],
  ['login-service', ['公司登录服务响应异常', '请稍后重试。若浏览器能正常访问，请将此页面交给 IT 核查。  (L7)']],
  ['login-network', ['客户端未能连接麦米', '请确认公司网络已连接。若浏览器可用，请让 IT 核对麦米的网络访问和系统代理。  (L8)']],
]);
if (loginIssues.has(phase)) {
  const [heading, advice] = loginIssues.get(phase);
  element('title').textContent = heading;
  element('detail').textContent = advice;
  if (phase.startsWith('history-')) retry.textContent = '重新检查';
  retry.hidden = false;
}

let refreshId = 0;
let retryState = false;
let startedAt;
let clock;
function showWait(active) {
  if (!active) {
    if (clock !== undefined) window.clearInterval(clock);
    clock = startedAt = undefined;
    element('duration').hidden = true;
    return;
  }
  if (startedAt !== undefined || !window.setInterval) return;
  startedAt = performance.now();
  clock = window.setInterval(() => {
    const seconds = Math.floor((performance.now() - startedAt) / 1000);
    if (seconds < 5 || startedAt === undefined) return;
    element('duration').textContent = '已等待 ' + seconds + ' 秒';
    element('duration').hidden = false;
  }, 1000);
}
function clearCode() {
  if (dialog.open) dialog.close();
  element('code-area').hidden = true;
  element('code').textContent = '';
  element('confirm-code').textContent = '';
}
// Only show steps reported by the host. No elapsed-time guesses or animation gates.
function showStage(current) {
  showWait(current === 'catalog' || current === 'workspace');
  for (const step of ['identity', 'catalog', 'workspace']) {
    element(step).ariaCurrent = step === current ? 'step' : null;
  }
  element('stages').hidden = !current;
}
async function refresh() {
  if (phase !== 'waiting') return;
  const id = ++refreshId;
  let state;
  try { state = await entry.action('state'); }
  catch {
    if (id !== refreshId) return;
    catalogId = undefined;
    retryState = true;
    clearCode();
    showStage(null);
    switchAccount.hidden = element('progress').hidden = true;
    element('title').textContent = '暂时无法读取登录进度';
    element('detail').textContent = '请刷新进度。无需再次打开浏览器或提交登录。';
    retry.textContent = '刷新进度';
    retry.hidden = false;
    return;
  }
  if (id !== refreshId) return;
  if (retryState) {
    element('title').textContent = '正在连接公司登录';
    element('detail').textContent = '正在准备企业身份验证，请稍候。';
    retryState = false;
  }
  catalogId = undefined;
  retry.hidden = switchAccount.hidden = true;
  if (state?.preparation === 'models' || state?.preparation === 'workspace' || state?.preparation === 'switching') {
    clearCode();
    const models = state.preparation === 'models';
    if (models && state.catalog) {
      showStage(null);
      const [title, detail] = catalogMessages[state.catalog.problem] ?? catalogMessages.unavailable;
      element('title').textContent = title;
      element('detail').textContent = detail;
      element('progress').hidden = true;
      catalogId = state.catalog.id;
      retry.textContent = '重新获取模型';
      retry.hidden = switchAccount.hidden = false;
      return;
    }
    if (state.preparation === 'switching') {
      showStage(null);
      element('title').textContent = '正在切换账号';
      element('detail').textContent = '正在退出当前账号，稍后请在公司登录页确认新账号。';
      element('progress').hidden = false;
      return;
    }
    element('title').textContent = models ? '正在获取可用模型' : '正在启动工作区';
    showStage(models ? 'catalog' : 'workspace');
    element('detail').textContent = models
      ? '公司登录已完成，正在加载你有权使用的模型。'
      : workspaceSteps[state.workspaceStage] ?? '公司登录已完成，无需再次确认。首次启动或电脑繁忙时可能需要几分钟。';
    element('progress').hidden = false;
    return;
  }
  if (!state || !/^[A-F0-9]{4}-[A-F0-9]{4}$/.test(state.code)) return;
  showStage('identity');
  element('progress').hidden = true;
  element('code').textContent = state.code;
  element('confirm-code').textContent = state.code;
  element('code-area').hidden = false;
  element('title').textContent = state.needsConfirmation ? '公司身份验证' : '等待浏览器确认';
  element('detail').textContent = state.needsConfirmation
    ? '完成身份验证后，麦米将打开你的工作区。'
    : '请在公司登录页核对验证码并确认，然后返回麦米。若页面无法打开，请联系 IT 检查公司网络和代理设置。';
  if (state.needsConfirmation && !dialog.open) dialog.showModal();
  if (!state.needsConfirmation && dialog.open) dialog.close();
}

const diagnose = element('diagnose');
diagnose.addEventListener('click', async () => {
  if (diagnose.disabled) return;
  diagnose.disabled = true;
  diagnose.textContent = '正在检查…';
  try {
    await entry.action('diagnose');
    diagnose.textContent = '环境自检';
  } catch {
    diagnose.textContent = '重试环境自检';
  } finally { diagnose.disabled = false; }
});

let answering = false;
async function answer(action) {
  if (answering) return;
  answering = true;
  try {
    await entry.action(action, element('confirm-code').textContent);
    dialog.close();
    await refresh();
  } catch {
    dialog.close();
    element('detail').textContent = '本次登录确认已结束。';
  } finally { answering = false; }
}
dialog.addEventListener('cancel', (event) => { event.preventDefault(); void answer('cancel'); });
for (const name of ['authorize', 'cancel']) element(name).addEventListener('click', () => void answer(name));
for (const name of ['retry', 'switch-account', 'update']) {
  const button = element(name);
  button.addEventListener('click', async () => {
    if (name !== 'update' && phase === 'waiting') {
      if (button.disabled) return;
      if (retryState && name === 'retry') {
        button.disabled = true;
        try { await refresh(); } finally { button.disabled = false; }
        return;
      }
      if (catalogId === undefined) return;
      const id = catalogId;
      catalogId = undefined;
      retry.disabled = switchAccount.disabled = true;
      try { await entry.action(name === 'retry' ? 'retry-models' : name, id); }
      catch { await refresh(); }
      finally { retry.disabled = switchAccount.disabled = false; }
      return;
    }
    button.disabled = true;
    try { await entry.action(name); }
    catch { element('detail').textContent = name === 'retry' ? '暂时无法重新启动，请稍后重试。' : '暂时无法检查更新，请稍后重试。'; }
    finally { button.disabled = false; }
  });
}
entry.onChange(() => void refresh());
void refresh();
