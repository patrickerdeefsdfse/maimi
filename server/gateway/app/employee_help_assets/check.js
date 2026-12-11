'use strict';
const run = document.querySelector('#run');
const copy = document.querySelector('#copy');
const statusLine = document.querySelector('#status');
const checks = document.querySelector('#checks');
const fallback = document.querySelector('textarea');
const labels = {gateway:'公司网关', session:'IAM 登录', models:'模型目录', workspace:'云端工作区','ew-skills':'物料与知识库技能授权'};
const severity = {ok:'正常',warn:'待确认',fail:'异常'};
let summary = '';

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
        const names = {'material-selection':'物料选型','enterprise-knowledge':'企业知识库'};
        const granted = result.granted.filter(id => Object.hasOwn(names,id)).map(id => names[id]);
        return ['ok',granted.length ? '本人工号已开通：'+granted.join('、')+'。' : '本人工号尚未开通这两项。需要试用时可联系管理员。',trace];
      }
      if (key === 'workspace' && result.status === 'inactive') return ['warn','当前没有就绪工作区。打开麦米对话即可申请工作区。',trace];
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
      const [level,message,trace] = result;
      const row=rows.get(key); row.dataset.level=level;
      const head=document.createElement('strong'); head.textContent=labels[key]+' · '+severity[level];
      const body=document.createElement('span'); body.textContent=message;
      if (trace && level === 'fail') body.textContent+=' 诊断码 '+trace;
      row.replaceChildren(head,body);
    }
    const gateway = probe('gateway').then(result=>show('gateway',result));
    const session = await probe('session'); show('session',session);
    await Promise.all([gateway,...['models','workspace','ew-skills'].map(async key=>{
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
