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
  element('detail').textContent = phase === 'cancelled' ? '准备好后，可在这里重新打开公司登录页。' : '请检查公司网络连接，然后重新登录。';
  retry.hidden = false;
}

let refreshId = 0;
async function refresh() {
  if (phase !== 'waiting') return;
  const id = ++refreshId;
  const state = await entry.action('state');
  if (id !== refreshId) return;
  catalogId = undefined;
  retry.hidden = switchAccount.hidden = true;
  if (state?.preparation === 'models' || state?.preparation === 'workspace' || state?.preparation === 'switching') {
    if (dialog.open) dialog.close();
    element('code-area').hidden = true;
    element('code').textContent = '';
    element('confirm-code').textContent = '';
    const models = state.preparation === 'models';
    if (models && state.catalog) {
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
      element('title').textContent = '正在切换账号';
      element('detail').textContent = '正在退出当前账号，稍后请在公司登录页确认新账号。';
      element('progress').hidden = false;
      return;
    }
    element('title').textContent = models ? '正在获取可用模型' : '正在启动工作区';
    element('detail').textContent = models
      ? '公司登录已完成，正在加载你有权使用的模型。'
      : workspaceSteps[state.workspaceStage] ?? '公司登录已完成，无需再次确认。首次启动或电脑繁忙时可能需要几分钟。';
    element('progress').hidden = false;
    return;
  }
  if (!state || !/^[A-F0-9]{4}-[A-F0-9]{4}$/.test(state.code)) return;
  element('progress').hidden = true;
  element('code').textContent = state.code;
  element('confirm-code').textContent = state.code;
  element('code-area').hidden = false;
  element('title').textContent = state.needsConfirmation ? '公司身份验证' : '等待浏览器确认';
  element('detail').textContent = state.needsConfirmation
    ? '完成身份验证后，麦米将打开你的工作区。'
    : '请在公司登录页核对验证码并确认，完成后返回麦米。';
  if (state.needsConfirmation && !dialog.open) dialog.showModal();
  if (!state.needsConfirmation && dialog.open) dialog.close();
}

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
