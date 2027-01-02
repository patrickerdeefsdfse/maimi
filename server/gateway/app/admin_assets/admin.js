(() => {
  'use strict';
  /** @typedef {'log-type'|'source'|'level'|'hours'|'alert-status'} FilterSelect */
  /** @typedef {'system-refresh'|'prev'|'next'} ActionButton */
  /** @template {string} K
   *  @typedef {K extends FilterSelect ? HTMLSelectElement :
   *    K extends ActionButton ? HTMLButtonElement :
   *    K extends 'keyword'|'audit-employee' ? HTMLInputElement :
   *    K extends 'export' ? HTMLAnchorElement : HTMLElement} LogElement
   */
  /** @template {string} K
   *  @param {K} id
   */
  const $ = id => /** @type {LogElement<K>} */ (document.getElementById(id));
  const tab = document.body.dataset.tab;
  const requested = location.hash.slice(1);
  if (requested === 'activity') { location.replace('/maimi/admin/?view=logs#audit'); return; }
  if (requested && requested !== tab && !location.search) {
    const target = Array.from(/** @type {NodeListOf<HTMLAnchorElement>} */ (document.querySelectorAll('.admin-menu a'))).find(link => link.dataset.tab === requested);
    if (target) { location.replace(target.href); return; }
  }
  if (tab === 'skills') {
    // The audit is now part of Logs. Keep the legacy activity page reachable by old bookmarks.
    const audit = /** @type {HTMLAnchorElement} */ (document.querySelector('#sections [data-panel="activity"]'));
    if (audit) { audit.href = '/maimi/admin/?view=logs#audit'; audit.removeAttribute('data-panel'); }
  }
  const unavailable = '暂时无法读取，请重试。';
  const get = async (url, options = {}) => {
    const response = await fetch(url, {credentials: 'same-origin', cache: 'no-store', ...options});
    if (!response.ok) throw new Error(response.status === 401 ? '登录已到期，请重新登录。' :
      response.status === 403 ? '当前账号没有此项权限。' : unavailable);
    return response.json();
  };
  function row(tag, values) {
    const tr = document.createElement('tr');
    for (const value of values) {
      const cell = document.createElement(tag);
      if (value instanceof Node) cell.append(value); else cell.textContent = value ?? '—';
      tr.append(cell);
    }
    return tr;
  }
  if (tab === 'system') {
    let ended = false;
    const controller = new AbortController();
    const read = url => get(url, {signal:controller.signal});
    window.addEventListener('maimi:web-session-ended', () => {
      ended = true; controller.abort();
      $('device-rows').replaceChildren(); $('outcome-rows').replaceChildren();
      for (const id of ['release-version','release-status','device-note','outcome-status']) $(id).textContent='';
      $('system-refresh').disabled = true;
    }, {once:true});
    async function refreshSystem() {
      $('system-refresh').disabled = true;
      const devices = document.body.dataset.monitor === 'true';
      $('device-versions').hidden = !devices;
      $('desktop-outcomes').hidden = !devices;
      const release = read('/v1/personal-cloud/web/navigation').then(({windows}) => {
        if (ended) return;
        $('release-version').textContent = windows?.version || '版本尚未登记';
        $('release-status').textContent = windows?.bytes ? 'Windows x64 · ' + (windows.bytes / 1048576).toFixed(1) + ' MiB' : 'Windows x64';
      }).catch(error => { if (!ended) { $('release-version').textContent = '发布信息暂未取得'; $('release-status').textContent = error.message; } });
      const history = devices && read('/v1/developer-monitor/history/day').then(data => {
        if (ended) return;
        const items = data.status === 'available' ? data.devices || [] : [];
        const outcomes = data.desktop_outcomes || [];
        const names = {runtime_main:'主程序异常',runtime_renderer:'界面异常',runtime_host:'工作区异常',
          update_check:'检查更新失败',update_download:'下载更新失败',update_install:'安装失败',installed:'目标版本启动成功'};
        const reasons = {network:'网络',disk:'磁盘',integrity:'文件校验',unknown:'待确定',none:'—'};
        $('outcome-rows').replaceChildren(...outcomes.map(o => row('td', [o.version, names[o.kind], reasons[o.reason], o.events])));
        const count = kind => outcomes.filter(o => o.kind === kind).reduce((total, o) => total + o.events, 0);
        const succeeded = count('installed'), completed = succeeded + count('update_install');
        $('outcome-status').textContent = data.status !== 'available' ? '回执统计暂不可用。' :
          !data.desktop_outcomes_complete && outcomes.length ? '显示回执数最多的 500 组。' :
          completed ? '已回报安装结果 ' + completed + ' 次，其中目标版本已启动 ' + succeeded + ' 次（' + (100*succeeded/completed).toFixed(1) + '%）。' :
          '尚无安装结果回执。支持上报的客户端登录后会补传；离线或尚未回报的设备不参与统计。';
        $('device-rows').replaceChildren(...items.map(item => row('td', [item.version, item.devices, item.recently_online])));
        $('device-note').textContent = data.status !== 'available' ? '设备采样暂不可用。' :
          items.length ? '按设备最近一次回执统计版本，保留期为 30 天。' : '保留期内尚无设备回执。';
      }).catch(error => { if (!ended) { $('device-rows').replaceChildren(); $('outcome-rows').replaceChildren(); $('device-note').textContent = error.message; $('outcome-status').textContent = error.message; } });
      await Promise.all([release, history]); $('system-refresh').disabled = ended;
    }
    $('system-refresh').addEventListener('click', refreshSystem); void refreshSystem(); return;
  }
  if (tab !== 'logs') return;
  const api = '/v1/developer-monitor/diagnostics/';
  let page = 1, generation = 0, active;
  const type = $('log-type');
  if (requested === 'audit' && type.querySelector('[value="audit"]')) type.value = 'audit';
  const times = new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Shanghai', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false});
  function time(value) {
    if (!value) return '—';
    const date = new Date(typeof value === 'number' ? value * 1000 : value);
    return Number.isFinite(date.getTime()) ? times.format(date) : '—';
  }
  function badge(value) {
    const pill = document.createElement('span');
    const labels = {WARN:'预警',ERROR:'错误',INFO:'信息',open:'待确认',acknowledged:'已确认',resolved:'已恢复'};
    pill.className = 'pill ' + (value === 'ERROR' ? 'danger' : value === 'WARN' || value === 'open' ? 'warn' : value === 'resolved' ? 'ok' : '');
    pill.textContent = labels[value] || value || '—'; return pill;
  }
  const actionName = {grant:'开通',revoke:'收回',publish:'发布',withdraw:'撤回',receipt:'接收回执',upload:'上传',plugin_admin_role:'管理员变更',web_network_review:'保密设置'};
  function ackButton(item) {
    if (item.status !== 'open') return '—';
    const button = document.createElement('button');
    button.type = 'button'; button.textContent = '确认已阅';
    button.addEventListener('click', async () => {
      button.disabled = true;
      try {
        await get(api + 'alerts/' + encodeURIComponent(item.id) + '/ack', {method:'POST'});
        await load();
      } catch (error) { $('log-status').textContent = error.message; button.disabled = false; }
    });
    return button;
  }
  function lines(first, second) {
    const group = document.createElement('div');
    group.textContent = first ?? '—';
    if (second) {
      const detail = document.createElement('small');
      detail.textContent = second;
      group.append(document.createElement('br'), detail);
    }
    return group;
  }
  function eventOrigin(item) {
    const scope = item.alert_scope || item.scope;
    const group = lines(item.source, scope);
    if (/^[a-f0-9]{32}$/.test(scope) && navigator.clipboard?.writeText) {
      const copy = document.createElement('button');
      copy.type = 'button';
      copy.textContent = '复制诊断码';
      copy.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(scope);
          copy.textContent = '已复制';
        } catch { copy.textContent = '请选中诊断码复制'; }
      });
      group.append(document.createElement('br'), copy);
    }
    return group;
  }
  function syncFilters() {
    const mode = type.value;
    (/** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll('[data-filter]'))).forEach(n => { n.hidden = !n.dataset.filter.split(' ').includes(mode); });
    $('pager').hidden = mode === 'audit'; $('notification').hidden = true;
  }
  async function load() {
    const revision = ++generation, mode = type.value;
    active?.abort(); active = new AbortController(); syncFilters();
    $('log-rows').replaceChildren(); $('prev').disabled = $('next').disabled = true;
    $('log-status').textContent = '正在读取…'; $('export').removeAttribute('href');
    const heads = mode === 'audit' ? ['操作时间','动作','插件 / 版本','操作人','员工','状态'] :
      mode === 'alerts' ? ['开始时间','级别','对象 / 告警码','原因与建议','状态','恢复时间','处理'] : ['时间','级别','来源 / 对象','事件 / 告警码','摘要与建议'];
    $('log-head').replaceChildren(row('th', heads));
    const end = Math.floor(Date.now() / 1000);
    const q = new URLSearchParams({page:String(page), page_size:'40', since:String(end - Number($('hours').value) * 3600), until:String(end), level:$('level').value});
    if ($('hours').value === '720') q.delete('since');
    if (mode !== 'audit') q.set('keyword', $('keyword').value.trim());
    let url;
    if (mode === 'audit') {
      const employee = $('audit-employee').value.trim().toUpperCase();
      if (employee && !/^M[0-9]{8}$/.test(employee)) { $('log-status').textContent = '请输入完整的员工工号。'; return; }
      url = '/v1/plugin-admin/activity?employee=' + encodeURIComponent(employee);
    } else if (mode === 'alerts') {
      q.set('status', $('alert-status').value); url = api + 'alerts?' + q;
    } else {
      q.set('source', $('source').value); url = api + 'events?' + q;
    }
    try {
      const data = await get(url, {signal:active.signal});
      if (revision !== generation) return;
      const items = data.items || [];
      const rows = items.map(item => mode === 'audit' ? [time(item.created_at), actionName[item.action] || item.action, [item.plugin_key,item.version].filter(Boolean).join(' / '),item.actor,item.employee,item.status] :
        mode === 'alerts' ? [time(item.first_seen),badge(item.level),lines(item.scope,item.code),lines(item.summary,item.suggested_action),badge(item.status),time(item.resolved_at),ackButton(item)] :
        [time(item.time),badge(item.level),eventOrigin(item),lines(item.code,item.alert_code),lines(item.summary,item.suggested_action)]);
      $('log-rows').replaceChildren(...rows.map(values => row('td', values)));
      const total = Number.isFinite(data.total) ? data.total : items.length;
      const pages = Math.max(1, Math.ceil(total / (data.page_size || 40)));
      $('log-status').textContent = !items.length ? '当前条件下没有记录。' : mode === 'audit' ? '最近 ' + items.length + ' 条操作' : '共 ' + total + ' 条 · 第 ' + page + ' / ' + pages + ' 页';
      if (data.notification === 'webhook' || data.notification === 'page_only') {
        $('notification').hidden = false;
        $('notification').textContent = data.notification === 'webhook' ? '已启用群通知' : '仅页面提醒';
      }
      if (mode === 'events') {
        const missing = Object.entries(data.coverage || {}).filter(([source,state]) =>
          ($('source').value === 'all' || source === $('source').value) && state.status !== 'observed');
        if (missing.length) $('log-status').textContent += ' · 暂无完整采样：' + missing.map(([source])=>source).join('、');
        const download = new URLSearchParams(q);
        download.set('page','1'); download.set('page_size','500');
        $('export').href = api + 'events/export?' + download;
      }
      $('prev').disabled = page <= 1; $('next').disabled = page >= pages;
    } catch (error) {
      if (revision === generation) { $('log-status').textContent = error.message || unavailable; $('prev').disabled = page <= 1; }
    }
  }
  type.addEventListener('change', () => { page = 1; void load(); });
  function invalidateExport(event) {
    if (event.target === type) return;
    ++generation; active?.abort(); $('export').removeAttribute('href');
    $('prev').disabled = $('next').disabled = true;
    $('log-status').textContent = '筛选条件已更改，点击查询查看结果。';
  }
  $('log-form').addEventListener('input', invalidateExport);
  $('log-form').addEventListener('change', invalidateExport);
  $('log-form').addEventListener('submit', event => { event.preventDefault(); page = 1; void load(); });
  $('prev').addEventListener('click', () => { page--; void load(); });
  $('next').addEventListener('click', () => { page++; void load(); });
  window.addEventListener('maimi:web-session-ended', () => { ++generation; active?.abort(); $('log-rows').replaceChildren(); $('export').removeAttribute('href'); });
  void load();
})();

// Personal MCP connections and browser-only write approvals.
(() => {
  'use strict';
  /** @template {string} K
   *  @param {K} id
   */
  const $ = id => /** @type {K extends 'refresh' ? HTMLButtonElement : HTMLElement} */ (document.getElementById('mc-' + id));
  if (document.body.dataset.tab !== 'mcp' || !document.getElementById('mcp-center')) return;
  const api = '/maimi/admin/mcp/';
  const controller = new AbortController();
  const clients = {dsh:'DSH / EW', workbuddy:'WorkBuddy'};
  const ids = /^[a-f0-9]{32}$/;
  const now = () => Date.now() / 1000;
  const stamp = time => new Date(time * 1000).toLocaleString('zh-CN', {month:'2-digit', day:'2-digit',
    hour:'2-digit', minute:'2-digit', hour12:false});
  const el = (tag, text, cls) => {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (cls) item.className = cls;
    return item;
  };
  function line(...nodes) {
    const row = el('div', null, 'mc-row');
    row.append(...nodes);
    return row;
  }
  function button(label, fn, cls) {
    const b = el('button', label, cls);
    b.type = 'button';
    b.onclick = fn;
    return b;
  }
  function note(where, text = '', error = false) {
    where.classList.toggle('mc-error', error);
    where.textContent = text;
    where.hidden = !text;
  }
  const hint = () => {
    const text = el('p', '', 'mc-message');
    text.setAttribute('role', 'status');
    text.hidden = true;
    return text;
  };
  function focus(node) {
    node.focus({preventScroll:true});
    node.scrollIntoView({block:'start'});
  }
  let services = [], pending = [], selected = '', client = 'dsh', ended = false;
  let grantTimer, pendingTimer, permanentEnabled = false;
  let token = '', eraseTimer, reviewTimer, reviewRound = 0, catalogRound = 0, busy = false;
  function clearToken() {
    token = '';
    clearTimeout(eraseTimer);
    $('secret')?.remove();
  }
  function end() {
    ended = true;
    controller.abort();
    clearTimeout(grantTimer);
    clearTimeout(pendingTimer);
    clearTimeout(reviewTimer);
    clearToken();
    $('admin')?.remove();
    pending = services = [];
    for (const id of ['list','detail','pending','review']) {
      $(id).replaceChildren();
      $(id).hidden = true;
    }
    $('refresh').disabled = true;
    note($('status'), '登录已结束，请重新登录。', true);
  }
  window.addEventListener('maimi:web-session-ended', end, {once:true});
  window.addEventListener('pagehide', end, {once:true});
  window.addEventListener('pageshow', e => { if (e.persisted) location.reload(); });
  async function request(path, body) {
    /** @type {RequestInit} */
    const options = {credentials:'same-origin', cache:'no-store', mode:'same-origin',
      signal:AbortSignal.any([controller.signal, AbortSignal.timeout(30000)]), redirect:'error'};
    if (body) Object.assign(options, {method:'POST', headers:{'Content-Type':'application/json','X-Maimi-MCP':'1'},
      body:JSON.stringify(body)});
    let res, result;
    try {
      res = await fetch(api + path, options);
      if (res.status === 401) end();
      result = await res.json();
    } catch {
      throw Error(body ? '未收到操作结果。请刷新状态并检查平台记录，避免重复操作。' : '读取失败，请稍后刷新状态。');
    }
    if (ended) throw Error('登录已结束。');
    if (!res.ok) throw Object.assign(Error(typeof result.detail === 'string' ? result.detail :
      '操作未完成，请刷新状态后重试。'), {status:res.status});
    return result;
  }

  const glyphs = {
    ce:'M3 3h18v18H3z M3 9h18 M9 9v12 M13 14l2 2 3-4',
    materials:'M3 7l9-5 9 5-9 5z M3 12l9 5 9-5 M3 17l9 5 9-5',
    hr:'M4 20v-7 M10 20V8 M16 20V4 M22 20H2',
    heatsink:'M3 19h18 M4 19v-4h16v4 M6 15V5 M10 15V5 M14 15V5 M18 15V5'
  };
  function icon(id) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('aria-hidden','true');
    svg.setAttribute('viewBox','0 0 24 24');
    const path = document.createElementNS(svg.namespaceURI, 'path');
    path.setAttribute('d', glyphs[id]);
    svg.append(path);
    return svg;
  }
  function cards() {
    $('list').replaceChildren(...services.map(s => {
      const b = button('', () => { if (!busy) showDetail(s, true); }, 'mc-card');
      const state = s.allowed ? '可接入' : s.status === 'denied' ? '暂无权限' : '暂不可用';
      b.append(line(icon(s.id), el('span', state, s.allowed ? 'mc-ok' : 'mc-muted')),
        el('strong', s.title), el('span', s.description, 'mc-muted'),
        line(el('span', s.tools.length + ' 个工具'), el('span', '接口详情 →')));
      b.setAttribute('aria-pressed', String(s.id === selected));
      b.setAttribute('aria-controls', 'mc-detail');
      return b;
    }));
  }
  function copy(label, value, status) {
    return button(label, async () => {
      const content = value();
      if (!content) return;
      try {
        await navigator.clipboard.writeText(content);
        note(status, label.slice(2) + '已复制。');
      } catch {
        note(status, '无法复制，请允许此站点使用剪贴板后重试。', true);
      }
    });
  }
  function configBlock(label, text) {
    const box = el('div', null, 'mc-sample'), status = hint();
    const pre = el('pre', text);
    pre.tabIndex = 0;
    box.append(line(el('b', label), copy('复制' + label, () => text, status)), status, pre);
    return box;
  }
  function credentials(s, key) {
    clearTimeout(grantTimer);
    const grant = s.clients[key];
    const permanent = grant.permanent === true && grant.expires === null;
    const isLive = () => grant.active && (permanent || grant.expires > now());
    const live = isLive();
    const area = el('div', null, 'mc-access'), status = hint();
    const create = button(live ? '重新生成令牌' : '生成个人令牌', () => change('issue'), 'mc-primary');
    const revoke = button('撤销授权', () => change('revoke'));
    create.disabled = !s.allowed || grant.issuancePaused === true || (permanent && !permanentEnabled);
    revoke.hidden = !live;
    const label = !live ? '未授权' : permanent ? '永久有效' : '临时授权至 ' + stamp(grant.expires);
    const caption = el('b', clients[key] + ' · ' + label);
    area.append(line(caption, create, revoke), status);
    if (live && !permanent) grantTimer = setTimeout(() => {
      if (ended || !area.isConnected || grant !== s.clients[key]) return;
      clearToken();
      caption.textContent = clients[key] + ' · 授权已到期';
      create.textContent = '生成个人令牌';
      revoke.hidden = true;
      if (!busy) note(status, '请生成新令牌并更新客户端的个人凭据。');
    }, Math.ceil((grant.expires - now()) * 1000));
    async function change(action) {
      if (busy || ended) return;
      const who = s.title + ' · ' + clients[key];
      if (action === 'revoke' && !confirm('撤销「' + who + '」的个人授权？已连接的客户端将无法继续调用。')) return;
      if (action === 'issue' && isLive() && !confirm('重新生成「' + who + '」令牌？旧令牌将立即失效。')) return;
      clearToken();
      busy = create.disabled = revoke.disabled = $('refresh').disabled = true;
      note(status, '正在更新授权…');
      try {
        const issuing = action === 'issue';
        const body = {service:s.id, client:key};
        if (issuing && permanentEnabled) body.permanent = true;
        const data = await request(action, body);
        if (ended) return;
        const forever = data.permanent === true && data.expires === null;
        if (issuing ? (!data.token || forever !== permanentEnabled || (!forever && !(data.expires > now()))) :
            !data.ok) throw Error('未确认授权结果，请刷新状态。');
        s.clients[key] = {active:issuing, permanent:forever, expires:issuing ? data.expires : 0,
          issuancePaused:!issuing && !permanentEnabled && (grant.issuancePaused || data.persistent === true)};
        pending = pending.filter(item => item.service !== s.id || item.client !== key);
        listPending();
        showDetail(s);
        if (!issuing) {
          note($('grant-info'), '授权已撤销。');
          return;
        }
        token = data.token;
        const message = hint();
        const secret = el('div', null, 'mc-secret');
        secret.id = 'mc-secret';
        secret.append(line(el('b','令牌已生成'), copy('复制令牌', () => token, message),
          button('收起令牌', clearToken)), el('p','60 秒内复制到本人客户端。请勿发到对话或共享配置。'), message);
        $('grant-info').after(secret);
        eraseTimer = setTimeout(clearToken, forever ? 60000 : Math.min(60000, Math.max(0, (data.expires - now()) * 1000)));
        secret.querySelector('button').focus();
      } catch (err) {
        if (!ended) note(status, err.message, true);
      } finally {
        if (!ended) {
          busy = revoke.disabled = $('refresh').disabled = false;
          create.disabled = !s.allowed || grant.issuancePaused === true || (permanent && !permanentEnabled);
        }
      }
    }
    status.id = 'mc-grant-info';
    return area;
  }
  function showDetail(s, move = false) {
    clearToken();
    selected = s.id;
    cards();
    const detail = $('detail'), tabs = line();
    tabs.classList.add('mc-tabs');
    for (const [key, label] of Object.entries(clients)) {
      const b = button(label, () => {
        if (busy || client === key) return;
        client = key;
        showDetail(s);
        (/** @type {HTMLButtonElement} */ (detail.querySelector('[aria-pressed=true]'))).focus();
      });
      b.setAttribute('aria-pressed', String(client === key));
      tabs.append(b);
    }
    const status = hint();
    const dsh = client === 'dsh';
    const title = line(el('h2', s.title), tabs);
    const address = line(el('code', s.url), copy('复制地址', () => s.url, status));
    const tools = el('div', null, 'mc-tools');
    tools.append(el('h3', '工具清单 · ' + s.tools.length));
    for (const tool of s.tools) {
      const entry = el('details');
      entry.append(el('summary', tool.name), el('p', tool.description), el('b','输入参数'),
        el('pre', JSON.stringify(tool.inputSchema, null, 2)));
      tools.append(entry);
    }
    const setup = el('div', null, 'mc-setup');
    const grant = s.clients[client];
    setup.append(el('h3','个人授权'), credentials(s, client),
      el('p','令牌仅适用于本人在此平台和客户端的连接。每次调用均核对当前业务权限。'));
    if (permanentEnabled || grant.permanent) {
      setup.append(el('p','永久令牌在退出麦米后仍可使用。撤销或重新生成后，原令牌立即失效。请妥善保管。'));
    }
    if (grant.issuancePaused && !grant.active) {
      setup.append(el('p','该连接已撤销。永久令牌恢复签发后可重新生成，原令牌继续失效。'));
    } else if (!permanentEnabled && grant.permanent) {
      setup.append(el('p','暂时无法重新生成永久令牌，当前授权仍可撤销。'));
    } else if (!permanentEnabled || (grant.active && !grant.permanent)) {
      setup.append(el('p','临时令牌最长有效 8 小时，退出麦米或网页登录过期后失效。' +
        (permanentEnabled ? '请重新生成一次，并将个人凭据替换为永久令牌。' : '')));
    }
    if (!s.allowed) setup.append(el('p', s.status === 'denied' ?
      '当前工号没有平台访问权限，暂时不能生成令牌。' : '暂时无法核对平台权限，请稍后刷新。', 'mc-error'));
    const key = 'MAIMI_' + s.id.toUpperCase();
    setup.append(el('h3', '客户端配置'),
      el('p', dsh ? '先复制模板到 DSH 或 EW 的 MCP 管理器。已有 servers 时只合并其中的服务条目，保留其他服务。' :
        '先把模板粘贴到 WorkBuddy 的自定义 MCP 设置。已有 mcpServers 时只合并其中的服务条目。'),
      el('p', dsh ? '再单独复制令牌，保存为个人凭据 ' + key + '。保留模板中的凭据引用，保存后连接。' :
        '再单独复制令牌，替换模板中的 <请替换为个人令牌>。保留 Bearer 和后面的空格，保存后连接。'));
    if (s.configs?.[client]) setup.append(configBlock('配置模板', JSON.stringify(s.configs[client], null, 2)));
    if (dsh && s.configs?.cordis) {
      const cordis = el('details');
      cordis.append(el('summary','使用 Cordis YAML'), configBlock('YAML', s.configs.cordis));
      setup.append(cordis);
    }
    if (s.id === 'ce') {
      const example = '从附件提取物料编码和待更新内容。用 ce_columns 核对可编辑列，' +
        '用 ce_rows 匹配物料和行版本。遇到重码先问我。调用 ce_preview 只填空白，' +
        '每批最多 50 行、100 格。先给我本批确认链接，等我确认并用 review_status 核实结果后再处理下一批。';
      const copied = hint();
      setup.append(el('h3','在 ' + clients[client] + ' 中更新看板'),
        el('p','连接后，在客户端附上文件，写明更新哪些列。可以复制下面的指令。'),
        el('blockquote', example), copy('复制回填指令', () => example, copied), copied,
        el('p','在麦米核对差异并确认后才会写入。下一批预览会替换当前链接。'));
    }
    if (s.id === 'heatsink') {
      const example = '请帮我在散热器型材库中匹配截面约 30×30 mm、长度 100 mm、单件重量约 35 g 的相似型材，' +
        '优先看 A/B 类，列出前 5 名并注明厂家、尺寸/米重偏差、波浪齿状态及网页详情直达链接。';
      const copied = hint();
      setup.append(el('h3','在 ' + clients[client] + ' 中查询散热器型材'),
        el('p','连接后可直接用自然语言查型材、找相似匹配或查铆脚。可复制下面的示例指令。'),
        el('blockquote', example), copy('复制查询示例', () => example, copied), copied);
    }
    const layout = el('div', null, 'mc-grid');
    layout.append(setup, tools);
    detail.replaceChildren(title, el('p', 'Streamable HTTP · 个人授权'), address, status, layout);
    detail.hidden = false;
    if (move) focus(detail);
  }
function listPending() {
    const area = $('pending');
    clearTimeout(pendingTimer);
    const current = pending.filter(task => task.expires > now() && ids.test(task.id));
    if (current.length) pendingTimer = setTimeout(listPending,
      Math.ceil((Math.min(...current.map(task => task.expires)) - now()) * 1000));
    area.replaceChildren(el('strong', '待确认 · ' + current.length));
    area.hidden = !current.length;
    for (const task of current) {
      const service = services.find(s => s.id === task.service);
      const b = button((service?.title || '修改') + ' · ' + stamp(task.expires) + ' 前确认', () => {
        if (busy) return;
        const target = '#review-' + task.id;
        if (location.hash === target) openReview(task.id);
        else location.hash = target;
      });
      area.append(b);
    }
  }
  function differences(service, p) {
    const table = el('table'), header = table.createTHead().insertRow(), body = table.createTBody();
    const ce = service === 'ce';
    const columns = ce ? ['行号 / 物料','列 / 字段','当前值','建议值','处理'] : ['模块','原名称','新名称','操作'];
    for (const text of columns) {
      const cell = el('th', text);
      cell.scope = 'col';
      header.append(cell);
    }
    function row(values, skipped) {
      const tr = body.insertRow();
      tr.classList.toggle('mc-skip', skipped);
      values.forEach((value, i) => {
        const cell = tr.insertCell();
        cell.append(el('span', columns[i], 'mc-caption'), el('span', value == null || value === '' ? '（空）' : value));
      });
    }
    if (ce) {
      const labels = {change:'写入', occupied:'非空跳过', same:'相同跳过'};
      for (const item of p.rows) for (const cell of item.changes) {
        row(['第 ' + item.rowId + ' 行\n' + item.material, cell.column + ' · ' + cell.header,
          cell.before, cell.after, labels[cell.status]], cell.status !== 'change');
      }
    } else {
      row([p.module_name, p.before, p.after, p.action === 'create' ? '新建子模块' : '重命名'], false);
    }
    const box = el('div', null, 'mc-diff');
    box.tabIndex = 0;
    box.append(table);
    return box;
  }
  function closeReview() {
    ++reviewRound;
    clearTimeout(reviewTimer);
    $('review').hidden = true;
    $('review').replaceChildren();
  }
  function reviewError(panel, id, err, submitted) {
    const stale = err.status === 404 || err.status === 409;
    if (stale) {
      pending = pending.filter(task => task.id !== id);
      listPending();
      if (location.hash === '#review-' + id) history.replaceState(null, '', location.pathname + location.search);
    }
    const help = el('div', null, 'mc-message');
    const unknown = submitted && (!err.status || err.status >= 500);
    if (unknown || stale) {
      const query = '请用 review_status 核对预览 ' + id + ' 的结果。结果不明时先核对原表，不要重复提交。';
      const copied = hint();
      help.append(el('p', '请回到生成预览的客户端，核对上一批是否已写入。'),
        copy('复制核对指令', () => query, copied), copied);
    }
    if (!stale) help.append(button('重新核对预览', () => { if (!busy) openReview(id); }));
    panel.append(help);
  }
  async function openReview(id) {
    if (busy) return;
    closeReview();
    clearToken();
    if (!ids.test(id) || ended) return;
    const round = reviewRound, panel = $('review');
    panel.hidden = false;
    panel.append(el('p', '正在核对本次修改…'));
    focus(panel);
    $('refresh').disabled = true;
    try {
      const {service, preview, expires, id:received} = await request('review/' + id);
      if (ended || round !== reviewRound) return;
      $('refresh').disabled = false;
      if (received !== id || !['ce','materials'].includes(service) || !(expires > now())) throw Error('预览已失效。');
      const ce = service === 'ce', status = hint(), p = preview;
      const title = ce ? '确认 CE 看板修改' : '确认子模块变更';
      const label = el('label', null, 'mc-check'), check = el('input');
      check.type = 'checkbox';
      label.append(check, '我已逐项核对，确认写入所列修改');
      const submit = button('确认写入', () => decide('approve'), 'mc-primary');
      const reject = button('拒绝修改', () => decide('reject'));
      const close = button('稍后处理', () => {
        history.replaceState(null, '', location.pathname + location.search);
        closeReview();
      });
      const summary = !ce ? '仅变更列出的子模块，附件内容保持不变。' :
        (p.blankOnly ? '只填空白' : '允许覆盖已有值') + ' · 将写入 ' + p.changedRows +
        ' 行，共 ' + p.changedCells + ' 个单元格，跳过 ' + p.skippedCells + ' 个。';
      panel.replaceChildren(line(el('h2', title), el('span', stamp(expires) + ' 前有效', 'mc-deadline')),
        el('p', summary, ce && !p.blankOnly ? 'mc-error' : ''), differences(service, p),
        el('p', '预览最长有效 10 分钟。同一平台和客户端再次生成预览后，旧预览失效。'),
        label, line(submit, reject, close), status);
      submit.disabled = true;
      check.onchange = () => { submit.disabled = !check.checked || now() >= expires; };
      function freeze() {
        check.disabled = submit.disabled = reject.disabled = true;
      }
      reviewTimer = setTimeout(() => {
        freeze();
        note(status, '预览已过期，请回到客户端重新生成。', true);
        listPending();
      }, Math.max(0, expires - now()) * 1000);
      async function decide(decision) {
        if (busy || check.disabled || now() >= expires || decision === 'approve' && !check.checked) return;
        clearTimeout(reviewTimer);
        freeze();
        busy = close.disabled = $('refresh').disabled = true;
        note(status, '正在提交…');
        try {
          const reply = await request('review/' + id, {decision});
          if (ended || round !== reviewRound) return;
          if (!reply.ok || reply.decision !== decision) throw Error('请先核对平台记录，避免重复提交。');
          const outcome = decision === 'reject' ? '已拒绝，本次没有写入。' :
            (ce ? '已写入 ' + reply.result.changedCells + ' 个单元格。' : '子模块变更已保存。');
          history.replaceState(null, '', location.pathname + location.search);
          panel.replaceChildren(el('h2',outcome));
          pending = pending.filter(task => task.id !== id);
          listPending();
          focus(panel);
        } catch (err) {
          if (!ended && round === reviewRound) {
            note(status, err.message, true);
            reviewError(panel, id, err, true);
          }
        } finally {
          if (!ended) busy = close.disabled = $('refresh').disabled = false;
        }
      }
    } catch (err) {
      if (!ended && round === reviewRound) {
        $('refresh').disabled = false;
        panel.replaceChildren(el('p', err.message, 'mc-error'));
        reviewError(panel, id, err, false);
      }
    }
  }
  function readHash() {
    if (!ended && !busy) openReview(location.hash.match(/^#review-([0-9a-f]{32})$/)?.[1] || '');
  }
  window.addEventListener('hashchange', readHash);
  async function load() {
    if (busy || ended) return;
    const round = ++catalogRound;
    clearToken();
    closeReview();
    $('refresh').disabled = true;
    $('detail').hidden = $('pending').hidden = true;
    for (const id of ['detail','list','pending']) $(id).replaceChildren();
    note($('status'), '正在核对平台权限…');
    try {
      const data = await request('catalog');
      if (ended || round !== catalogRound) return;
      services = data.services;
      permanentEnabled = data.permanentEnabled === true;
      pending = data.pending || [];
      const first = services.find(s => s.id === selected) || services.find(s => s.allowed) || services[0];
      if (!first) throw Error('暂无可用接口。');
      note($('status'));
      listPending();
      showDetail(first);
      readHash();
    } catch (err) {
      if (!ended && round === catalogRound) note($('status'), err.message, true);
    } finally {
      if (!ended && round === catalogRound) $('refresh').disabled = false;
    }
  }
  function grantAdmin() {
    if (document.getElementById('mcp-center').dataset.grantAdmin !== 'true') return;
    const box = el('details', null, 'mc-box');
    box.id = 'mc-admin';
    const field = el('input'), result = el('div'), status = hint();
    field.type = 'text';
    field.maxLength = 9;
    field.placeholder = '工号';
    field.autocomplete = 'off';
    field.setAttribute('aria-label', '查询员工的 MCP 授权');
    const search = button('查询授权', () => run(false), 'mc-primary');
    const revoke = button('撤销全部令牌', () => run(true));
    revoke.hidden = true;
    field.oninput = () => {
      revoke.hidden = true;
      result.replaceChildren();
      note(status);
    };
    field.onkeydown = event => { if (event.key === 'Enter' && !event.isComposing) search.click(); };
    box.append(el('summary', '管理员 · 员工令牌管理'),
      el('p', '按工号查询个人令牌，或撤销该员工在全部平台和客户端上的现有令牌。此操作不改变业务权限，也不会阻止重新签发。', 'mc-muted'),
      line(field, search, revoke), status, result);
    $('status').before(box);
    let subject = '';
    async function run(remove) {
      if (ended || field.disabled || busy) return;
      const employee = field.value.trim().toUpperCase();
      if (!/^M[0-9]{8}$/.test(employee)) return note(status, '请输入 M 开头的完整工号。', true);
      if (remove && (revoke.hidden || employee !== subject ||
          !confirm('确认撤销 ' + employee + ' 在全部平台及客户端上的 MCP 令牌和待确认的修改？此操作无法撤回。'))) return;
      field.disabled = search.disabled = revoke.hidden = true;
      result.replaceChildren();
      note(status, remove ? '正在撤销…' : '正在查询…');
      try {
        const data = await request(remove ? 'revoke-all' : 'lookup', {employee});
        if (!data.ok || data.employee !== employee || !Array.isArray(data.active)) throw Error('请重新查询授权。');
        subject = employee;
        if (remove) {
          note(status, employee + ' 的所有现有 MCP 令牌已撤销。');
          await load();
          return;
        }
        note(status, employee + ' · 有效令牌 ' + data.active.length + ' 个');
        for (const row of data.active) {
          const title = services.find(s => s.id === row.service)?.title || row.service;
          const when = row.issued_at ? '签发于 ' + new Date(row.issued_at * 1000).toLocaleString('zh-CN') : '未记录签发时间';
          result.append(line(el('strong', title), el('span', clients[row.client]), el('span', when, 'mc-muted'),
            el('span', row.expires == null ? '永久有效' : '至 ' + stamp(row.expires))));
        }
        revoke.hidden = !data.active.length;
      } catch (err) {
        if (!ended) note(status, err.message + (remove ? ' 请重新查询以核对结果。' : ''), true);
      } finally {
        field.disabled = search.disabled = false;
      }
    }
  }
  grantAdmin();
  $('refresh').onclick = load;
  load();
})();
