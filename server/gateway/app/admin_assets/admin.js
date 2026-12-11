(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const tab = document.body.dataset.tab;
  const requested = location.hash.slice(1);
  if (requested === 'activity') { location.replace('/maimi/admin/?view=logs#audit'); return; }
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
    document.querySelectorAll('[data-filter]').forEach(n => { n.hidden = !n.dataset.filter.split(' ').includes(mode); });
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
