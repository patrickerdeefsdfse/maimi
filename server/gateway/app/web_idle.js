(() => {
  'use strict';
  const endpoint = '/v1/iam/web-activity';
  const request = window.fetch.bind(window);
  let timer, lastSent = 0, inFlight = false, touched = false, trailing;
  let confirmed = false, dialog, dismissed = false, banner;
  const passivePage = ['/maimi/', '/maimi/plugins/', '/maimi/monitor/'].includes(location.pathname);
  function loginUrl() {
    let dest = ['/maimi/monitor/', '/maimi/plugins/', '/maimi/admin/', '/v1/personal-cloud/history/view'].includes(location.pathname)
      ? location.pathname : '/maimi/web/';
    if (dest === '/maimi/admin/' && ['skills','logs','monitor','system','mcp'].includes(document.body.dataset.tab))
      dest += '?view=' + document.body.dataset.tab;
    return '/v1/iam/login?return_to=' + encodeURIComponent(dest);
  }
  function expired() {
    if (dialog || dismissed || (!confirmed && passivePage)) return;
    clearTimeout(timer);
    clearTimeout(trailing);
    window.dispatchEvent(new Event('maimi:web-session-ended'));
    dialog = document.createElement('dialog');
    dialog.setAttribute('aria-labelledby', 'maimi-idle-title');
    const title = document.createElement('h2');
    title.id = 'maimi-idle-title'; title.textContent = '请重新登录麦米';
    const copy = document.createElement('p');
    copy.textContent = '当前网页版会话已结束。重新加载后可继续使用。';
    const button = document.createElement('button');
    button.type = 'button'; button.autofocus = true; button.textContent = '重新加载';
    button.onclick = () => { location.assign(loginUrl()); };
    dialog.addEventListener('cancel', event => event.preventDefault());
    if (location.pathname === '/maimi/web/chat') {
      const actions = document.createElement('div');
      actions.className = 'maimi-idle-actions';
      const defer = document.createElement('button');
      defer.type = 'button'; defer.className = 'maimi-idle-secondary';
      defer.textContent = '暂不刷新（先复制内容）';
      defer.onclick = () => {
        dismissed = true;
        try { dialog.close?.(); } catch {}
        dialog.remove(); dialog = undefined;
        if (banner) return;
        banner = document.createElement('section');
        banner.id = 'maimi-idle-banner';
        banner.setAttribute('role', 'alert');
        const note = document.createElement('span');
        note.textContent = '当前网页版会话已结束，可先复制页面内容，完成后点击重新登录。';
        const relogin = document.createElement('button');
        relogin.type = 'button'; relogin.textContent = '重新登录';
        relogin.onclick = () => { location.assign(loginUrl()); };
        banner.append(note, relogin);
        document.body.append(banner);
      };
      actions.append(button, defer);
      dialog.append(title, copy, actions);
    } else {
      dialog.append(title, copy, button);
    }
    document.body.append(dialog); dialog.showModal(); button.focus();
  }
  async function check() {
    if (dialog || dismissed || inFlight) return;
    clearTimeout(timer);
    clearTimeout(trailing);
    inFlight = true;
    const active = touched;
    if (active) lastSent = Date.now();
    touched = false;
    try {
      const response = await request(endpoint, {method:active?'POST':'GET', credentials:'same-origin',
        cache:'no-store', signal:AbortSignal.timeout(8000)});
      if (response.status === 401) { expired(); return; }
      if (!response.ok) throw Error();
      const {remaining_seconds: remaining} = await response.json();
      if (!Number.isInteger(remaining) || remaining < 0 || remaining > 7200) throw Error();
      confirmed = true;
      if (active) lastSent = Date.now();
      timer = setTimeout(check, Math.max(1, remaining) * 1000);
    } catch {
      if (active) touched = true;
      timer = setTimeout(check, 10000);
    } finally {
      inFlight = false;
      if (touched && !dialog && !dismissed) schedule();
    }
  }
  // A resource 401 can be from a workspace or plugin. A passive IAM check
  // settles whether this browser needs to sign in, without extending its idle deadline.
  let verification, lastVerification = -Infinity;
  async function verify() {
    if (dialog || dismissed || verification || performance.now() - lastVerification < 5000) return;
    lastVerification = performance.now();
    verification = true;
    try {
      const response = await request(endpoint, {method:'GET', credentials:'same-origin',
        cache:'no-store', signal:AbortSignal.timeout(8000)});
      if (response.status === 401) expired();
    } catch { /* Transport failure leaves the ordinary idle check in charge. */ }
    finally { verification = false; }
  }
  function schedule() {
    clearTimeout(trailing);
    trailing = setTimeout(check, Math.max(0, 15000 - (Date.now() - lastSent)));
  }
  function activity(event) {
    if (event.isTrusted && !dialog && !dismissed && (confirmed || !passivePage)) {
      touched = true; schedule();
    }
  }
  const watched = new WeakSet();
  function watch(doc) {
    if (!doc || watched.has(doc)) return;
    watched.add(doc);
    for (const event of ['keydown','pointerdown','wheel','input','touchstart'])
      doc.addEventListener(event,activity,{capture:true,passive:true});
    function frame(node) { try { watch(node.contentDocument); } catch {} }
    doc.addEventListener('load',e=>{if(e.target?.tagName==='IFRAME')frame(e.target);},true);
    for (const node of doc.querySelectorAll('iframe')) frame(node);
  }
  function watchWorkspaceRecovery() {
    const session = window.__MEGMEET_WEB_SESSION__;
    if (location.pathname !== '/maimi/web/chat' || !session) return;
    let notice, attempted = false;
    function render() {
      const {status} = session.getSnapshot();
      if (status === 'recovering') attempted = true;
      // The native adapter can be absent briefly during initial binding or idle
      // disposal. Only report its absence when a recovery actually requested it.
      const failed = status === 'recovery_failed' || status === 'refresh_waiting' ||
        (status === 'transport_unavailable' && attempted);
      if (status !== 'recovering' && status !== 'queued' && !failed) attempted = false;
      if (!failed || document.hidden || navigator.onLine === false || dialog) {
        notice?.remove(); notice = undefined;
        return;
      }
      if (notice) return;
      notice = document.createElement('section');
      notice.id = 'maimi-workspace-recovery';
      notice.setAttribute('role', 'status');
      const text = document.createElement('span');
      text.textContent = '工作区连接未恢复，当前输入已保留。';
      const button = document.createElement('button');
      button.type = 'button'; button.textContent = '重新连接';
      button.onclick = () => session.resume();
      notice.append(text, button);
      document.body.append(notice);
    }
    session.subscribe(render);
    document.addEventListener('visibilitychange', render);
    window.addEventListener('offline', render);
    window.addEventListener('online', render);
    render();
  }
  function start() {
    watch(document);
    watchWorkspaceRecovery();
    window.addEventListener('maimi:verify-web-session', verify);
    // The first load already checks below. A page restored from the browser
    // cache needs a new deadline because its timers were suspended.
    window.addEventListener('pageshow', event => { if (event.persisted) void check(); });
    window.addEventListener('online', check);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) void check(); });
    void check();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, {once:true});
  else start();
})();
