(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const tab = document.body.dataset.tab;
  const requested = location.hash.slice(1);
  if (requested && requested !== tab && !location.search) {
    const target = Array.from(document.querySelectorAll('.admin-menu a')).find(link => link.dataset.tab === requested);
    if (target) { location.replace(target.href); return; }
  }
  if (tab === 'skills') {
    // The audit is now part of Logs. Keep the legacy activity page reachable by old bookmarks.
    const audit = document.querySelector('#sections [data-panel="activity"]');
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
    async function refreshSystem() {
      $('system-refresh').disabled = true;
      const devices = document.body.dataset.monitor === 'true';
      $('device-versions').hidden = !devices;
      const release = get('/v1/personal-cloud/web/navigation').then(({windows}) => {
        $('release-version').textContent = windows?.version || '版本尚未登记';
        $('release-status').textContent = windows?.bytes ? 'Windows x64 · ' + (windows.bytes / 1048576).toFixed(1) + ' MiB' : 'Windows x64';
      }).catch(error => { $('release-version').textContent = '发布信息暂未取得'; $('release-status').textContent = error.message; });
      const history = devices && get('/v1/developer-monitor/history/day').then(data => {
        const items = data.status === 'available' ? data.devices || [] : [];
        $('device-rows').replaceChildren(...items.map(item => row('td', [item.version, item.devices, item.recently_online])));
        $('device-note').textContent = data.status !== 'available' ? '设备采样暂不可用。' :
          items.length ? '按最近一天采集的设备回执统计。' : '最近一天尚无设备回执。';
      }).catch(error => { $('device-rows').replaceChildren(); $('device-note').textContent = error.message; });
      await Promise.all([release, history]); $('system-refresh').disabled = false;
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
  function syncFilters() {
    const mode = type.value;
    document.querySelectorAll('[data-filter]').forEach(n => { n.hidden = !n.dataset.filter.split(' ').includes(mode); });
    $('pager').hidden = mode === 'audit'; $('notification').hidden = true;
  }
  async function load() {
    const revision = ++generation, mode = type.value;
    active?.abort(); active = new AbortController(); syncFilters();
    $('log-rows').replaceChildren(); $('prev').disabled = $('next').disabled = true;
    $('log-status').textContent = '正在读取…'; $('export').removeAttribute('href');
    const heads = mode === 'audit' ? ['操作时间','动作','插件 / 版本','操作人','员工','状态'] :
      mode === 'alerts' ? ['开始时间','级别','节点或组件 / 摘要','状态','恢复时间','处理'] : ['时间','级别','来源','事件代码','摘要'];
    $('log-head').replaceChildren(row('th', heads));
    const end = Math.floor(Date.now() / 1000);
    const q = new URLSearchParams({page:String(page), page_size:'40', since:String(end - Number($('hours').value) * 3600), until:String(end), level:$('level').value});
    if ($('hours').value === '720') q.delete('since');
    let url;
    if (mode === 'audit') {
      const employee = $('audit-employee').value.trim().toUpperCase();
      if (employee && !/^M[0-9]{8}$/.test(employee)) { $('log-status').textContent = '请输入完整的员工工号。'; return; }
      url = '/v1/plugin-admin/activity?employee=' + encodeURIComponent(employee);
    } else if (mode === 'alerts') {
      q.set('status', $('alert-status').value); url = api + 'alerts?' + q;
    } else {
      q.set('source', $('source').value); q.set('keyword', $('keyword').value.trim()); url = api + 'events?' + q;
    }
    try {
      const data = await get(url, {signal:active.signal});
      if (revision !== generation) return;
      const items = data.items || [];
      const rows = items.map(item => mode === 'audit' ? [time(item.created_at), actionName[item.action] || item.action, [item.plugin_key,item.version].filter(Boolean).join(' / '),item.actor,item.employee,item.status] :
        mode === 'alerts' ? [time(item.first_seen),badge(item.level),[item.scope,item.summary || item.code].filter(Boolean).join(' · '),badge(item.status),time(item.resolved_at),ackButton(item)] :
        [time(item.time),badge(item.level),item.source,item.code,item.summary]);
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
      if (revision === generation) $('log-status').textContent = error.message || unavailable;
    }
  }
  type.addEventListener('change', () => { page = 1; void load(); });
  $('log-form').addEventListener('submit', event => { event.preventDefault(); page = 1; void load(); });
  $('prev').addEventListener('click', () => { page--; void load(); });
  $('next').addEventListener('click', () => { page++; void load(); });
  window.addEventListener('maimi:web-session-ended', () => { ++generation; active?.abort(); $('log-rows').replaceChildren(); $('export').removeAttribute('href'); });
  void load();
})();
