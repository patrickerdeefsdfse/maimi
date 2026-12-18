'use strict';
const run = document.querySelector('#run');
const copy = document.querySelector('#copy');
const statusLine = document.querySelector('#status');
const checks = document.querySelector('#checks');
const fallback = document.querySelector('textarea');
const labels = {gateway:'公司网关', session:'IAM 登录', models:'模型目录', workspace:'云端工作区','ew-skills':'物料与知识库技能'};
const severity = {ok:'正常',warn:'待确认',fail:'异常',inactive:'未就绪',unassigned:'未开通'};
let summary = '';

// Only the IAM-protected employee dashboard requests the aggregate service overview.
const overview = document.querySelector('#service-overview');
async function refreshOverview() {
  const service = overview.querySelector('#app-state');
  const chat = overview.querySelector('#chat-wait');
  const task = overview.querySelector('#task-wait');
  const sample = overview.querySelector('#sample');
  const waiting = n => Number.isSafeInteger(n) && n >= 0 ? n + ' 个' : '未知';
  service.textContent = chat.textContent = task.textContent = '检查中';
  sample.textContent = '正在读取服务概况…';
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8500);
  try {
    const response = await fetch('/v1/developer-monitor/overview', {credentials:'same-origin',
      mode:'same-origin', redirect:'error', cache:'no-store', signal:controller.signal});
    if (!response.ok) throw Error();
    const data = await response.json();
    const time = new Date(data.sampled_at * 1000);
    const fresh = data.freshness === 'fresh' && Number.isFinite(data.sampled_at) &&
      data.sampled_at > 0 && Number.isFinite(time.getTime());
    service.textContent = !fresh ? '未知' : ['available','application_ready'].includes(data.app_status)
      ? '可用' : data.app_status === 'unhealthy' ? '异常' : '未知';
    chat.textContent = waiting(data.waiting?.chat);
    task.textContent = waiting(data.waiting?.execution);
    sample.textContent = (fresh ? '应用采样时间 ' + time.toLocaleString('zh-CN') :
      data.freshness === 'stale' ? '应用采样已过期' : '应用采样暂不可用') +
      '。排队数为全站等候中的请求，未知项请稍后刷新。';
  } catch {
    service.textContent = chat.textContent = task.textContent = '未知';
    sample.textContent = '暂时无法读取服务概况，请稍后刷新。你仍可查看下方的个人自检结果。';
  } finally { clearTimeout(timer); }
}

function ewResult({granted,configuration},trace) {
  if (!granted.length) return ['unassigned','需要使用时可联系管理员开通。',trace];
  const sources = {'material-selection':'物料','enterprise-knowledge':'知识库'};
  const states = {configured:'已配置',binding_required:'需绑定本人密钥',scope_required:'请管理员设置允许检索的库',
    service_required:'请管理员核对接口和服务凭据',review_required:'请管理员配置本人写入复核入口',unknown:'配置暂时无法核实'};
  const ready = [], pending = new Map();
  let needsBinding = false;
  for (const key of granted) {
    const item = configuration?.[key];
    const name = item?.name || key;
    if (item?.status === 'configured') { ready.push(name); continue; }
    const parts = [];
    for (const [source,state] of Object.entries(item?.sources || {})) {
      if (!Object.hasOwn(sources,source)) continue;
      if (state === 'binding_required') needsBinding = true;
      parts.push(sources[source] + (Object.hasOwn(states,state) ? states[state] : states.unknown));
    }
    const reason = (item?.status === 'partial' ? '部分就绪，' : '') + (parts.join('，') || states.unknown);
    if (!pending.has(reason)) pending.set(reason,[]);
    pending.get(reason).push(name);
  }
  const lines = ['已分发 ' + granted.length + ' 项。仅检查本地配置，未查询业务数据。'];
  if (ready.length) lines.push('已配置　' + ready.join('、'));
  for (const [reason,names] of pending) lines.push(names.join('、') + '　' + reason);
  return [pending.size?'warn':'ok',lines.join('\n'),trace,needsBinding];
}

async function probe(key) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8500);
  let trace = '';
  try {
    const gateway = key === 'gateway';
    const response = await fetch(gateway ? '/maimi/download?view=check' : '/v1/personal-cloud/self-check/' + key,
      {method:gateway?'HEAD':'GET', credentials:'same-origin', mode:'same-origin', redirect:'error', cache:'no-store', signal:controller.signal});
    const id = response.headers.get('X-Maimi-Trace-Id') || '';
    if (/^[a-f0-9]{32}$/.test(id)) trace = id;
    if (response.status === 401) return ['warn','请先在麦米对话中完成公司登录，再点自检。',trace];
    if (response.status === 403) return ['fail','当前会话无权读取此项。请重新进入公司入口。',trace];
    if (!response.ok) throw Error();
    if (gateway) {
      if (response.headers.get('X-Maimi-Service') !== 'gateway') throw Error();
    } else {
      const result = await response.json();
      if (result.check !== key) throw Error();
      if (key === 'ew-skills' && result.status === 'grants_checked' && Array.isArray(result.granted)) {
        return ewResult(result,trace);
      }
      if (key === 'workspace' && result.status === 'inactive') return ['inactive','打开麦米对话即可申请工作区。',trace];
      if (key === 'models' && result.status === 'empty') return ['warn','当前账号没有可用模型。请联系管理员核对模型授权。',trace];
      if (result.status !== 'ready') throw Error();
    }
    return ['ok', {gateway:'已连到公司网关。', session:'当前登录有效。', models:'当前账号有可用模型。', workspace:'当前工作区已就绪。'}[key],trace];
  } catch {
    return ['fail', {gateway:'请检查公司网络连接或稍后重试。', session:'登录服务未返回结果，请重试。', models:'模型目录当前未能读取，请重试或联系管理员。', workspace:'工作区状态暂时无法读取，请稍后重试。','ew-skills':'技能授权状态暂时无法读取，请稍后重试。'}[key],trace];
  } finally { clearTimeout(timer); }
}

run.addEventListener('click', async () => {
  run.disabled = true; copy.hidden = true; fallback.hidden = true; fallback.value = ''; summary = '';
  statusLine.textContent = '正在检查…'; checks.replaceChildren();
  const keys = Object.keys(labels);
  const rows = new Map(keys.map(key => {
    const row = document.createElement('li'); row.textContent = labels[key] + ' · 检查中'; checks.append(row);
    return [key,row];
  }));
  try {
    // Check the signed-in account once; avoid redundant auth failures or dependent work.
    const results = new Map();
    function show(key, result) {
      results.set(key,result);
      const [level,message,trace,needsBinding] = result;
      const row=rows.get(key); row.dataset.level=level;
      const head=document.createElement('strong'); head.textContent=labels[key]+' · '+severity[level];
      const body=document.createElement('span');
      message.split('\n').forEach((line,index)=>{
        if (index) body.append(document.createElement('br'));
        body.append(line);
      });
      if (trace && level === 'fail') body.append(' 诊断码 '+trace);
      if (key === 'ew-skills' && needsBinding) {
        const link=document.createElement('a');
        link.href='/v1/connectors/ew/credentials'; link.textContent='管理 EW 个人密钥';
        body.append(document.createElement('br'),link);
      }
      row.replaceChildren(head,body);
    }
    const overviewResult = overview && refreshOverview();
    const gateway = probe('gateway').then(result=>show('gateway',result));
    const session = await probe('session'); show('session',session);
    await Promise.all([overviewResult,gateway,...['models','workspace','ew-skills'].map(async key=>{
      show(key,session[0] === 'ok'?await probe(key):['warn','登录检查通过后可检查此项。','']);
    })]);
    summary=['麦米环境自检（网页）',new Date().toISOString(),...keys.map(key=>{
      const [level,message,trace]=results.get(key);
      return labels[key]+' · '+severity[level]+'　'+message+(trace && level==='fail'?'　'+trace:'');
    })].join('\n');
    copy.hidden=false; statusLine.textContent='检查完成。';
  } finally {run.disabled=false;}
});
copy.addEventListener('click', async () => {
  try { await navigator.clipboard.writeText(summary); statusLine.textContent='已复制诊断摘要。'; }
  catch { fallback.value=summary; fallback.hidden=false; fallback.focus(); fallback.select(); statusLine.textContent='请复制已选中的摘要。'; }
});
if (overview) run.click();
