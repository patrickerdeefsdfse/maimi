// Synthetic browser test. Every HTTP request is fulfilled locally. No IAM or real directory.
'use strict';
const {chromium}=require('playwright');
const path=require('node:path'),fs=require('node:fs'),assert=require('node:assert/strict');
const html=fs.readFileSync(path.join(__dirname,'../gateway/app/portal_theme/hr_permissions.html'),'utf8');
const origin='https://hr-bi.invalid/maimi/ai/hr/permissions/';
const revision='3'.repeat(64);
const [A,B,C,D]=[1,2,3,4].map(n=>'M'+String(n).padStart(8,'0'));
const X='d'+'a'.repeat(16),Y='d'+'b'.repeat(16),Z='d'+'c'.repeat(16);
const scopes=[['s01','测试一部'],['s02','测试二部'],[X,'测试一部 / 研发组'],[Y,'测试二部 / 策划组'],[Z,'测试一部 / 长名称验证'.repeat(7)]].map(([id,name])=>({id,name}));
const csp="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; form-action 'none'; frame-ancestors 'none'";
const mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

async function test(browser,width,mode){
  const mobile=width<650;
  const page=await browser.newPage({viewport:{width,height:mobile?750:800},acceptDownloads:true,serviceWorkers:'block'});
  page.setDefaultTimeout(4000);
  const calls=[],exports=[],errors=[];
  page.on('pageerror',()=>errors.push('runtime'));
  page.on('console',msg=>{if(msg.type()==='error'&&!msg.text().includes('409'))errors.push('console')});
  const modern=mode!=='legacy',enabled=mode==='multi';
  const state={revision,scopes,grants:[
    {employee:A,name:'测试甲',scope:'s01',...(enabled?{scopes:['s01',X]}:{})},
    {employee:B,scope:Y},
    {employee:C,scope:'s02',name:'测试乙',...(enabled?{scopes:['s02',Y]}:{})}
  ]};
  if(modern)state.multiEnabled=enabled;
  if(enabled)state.nameWarning=true;
  let conflict=false;
  await page.route('**/*',async route=>{
    const req=route.request();
    if(req.url()===origin)return route.fulfill({body:html,headers:{'content-security-policy':csp,'content-type':'text/html; charset=utf-8'}});
    if(!req.url().startsWith(origin)||req.headers()['x-maimi-hr']!=='1'){
      errors.push('unexpected request');return route.abort();
    }
    if(req.url()===origin+'state'&&req.method()==='GET')return route.fulfill({json:state});
    const data=req.postDataJSON();
    if(req.url()===origin+'export'&&req.method()==='POST'){
      exports.push(data);
      return route.fulfill({body:'SYNTHETIC',headers:{'content-type':mime,'x-maimi-row-count':String((data.employees||state.grants).length)}});
    }
    if(req.url()===origin+'apply'&&req.method()==='POST'){
      calls.push(data);
      if(conflict)return route.fulfill({status:409,json:{detail:'refresh'}});
      delete state.nameWarning;
      const selected=data.scopes||[data.scope];
      for(const employee of data.employees){
        if(data.action==='remove')state.grants=state.grants.filter(g=>g.employee!==employee);
        else{
          const row=state.grants.find(g=>g.employee===employee)||{employee};
          if(data.action==='add')state.grants.push(row);
          row.scope=selected[0];if(modern)row.scopes=selected;
        }
      }
      return route.fulfill({json:state});
    }
    errors.push('unexpected route');return route.abort();
  });
  const $=s=>page.locator(s);
  const click=s=>$(s).click();
  const fill=(s,t)=>$(s).fill(t);
  const scope=(picker,id)=>click('#'+picker+' input[value="'+id+'"]');
  const assertFit=async selector=>assert(await page.evaluate(sel=>{
    const elem=document.querySelector(sel);
    return elem.scrollWidth<=elem.clientWidth+1;
  },selector),'horizontal overflow '+selector);
  const confirm=async()=>{await click('#apply');await $('#dialog').waitFor({state:'hidden'})};
  await page.goto(origin);
  await $('#list tr').first().waitFor();
  assert.equal(await $('#name-warning').isVisible(),enabled);
  if(enabled)assert((await $('#name-warning').textContent()).includes('按工号核对'));
  await assertFit('body');await assertFit('#desk .table');
  assert.equal(await $('#list tr').count(),3);
  assert.equal(await $('#list tr:nth-child(2) td:nth-child(3)').innerText(),'');
  await fill('#query','测试甲');assert.equal(await $('#list tr').count(),1);
  await fill('#query','策划组');assert.equal(await $('#list tr').count(),enabled?2:1);
  await fill('#query','');
  if(!enabled){
    await click('#list tr:first-child button:first-child');
    assert.equal(await $('#target input[type=radio]:checked').count(),1);
    await scope('target',Y);
    await click('#apply');await confirm();
    assert.deepEqual(calls[0],{revision,action:'change',employees:[A],scope:Y});
  }else{
    assert.equal(await $('#list tr:first-child .scope-list span').count(),2);
    await click('#scope-filter');
    await scope('filter',X);
    await fill('#filter-query','策划');
    await scope('filter',Y);
    assert.equal(await $('#filter-tags button').count(),2);
    await click('#scope-form button[type=submit]');
    assert.equal(await $('#list tr').count(),3);
    await click('#active-scopes button:first-child');
    assert.equal(await $('#list tr').count(),2);
    await click('#scope-filter');await click('#filter-clear');await click('#filter-cancel');
    assert.equal(await $('#list tr').count(),2);
    await click('#active-scopes button');
    await $('#level').selectOption('s');
    assert.equal(await $('#list tr').count(),2);
    await click('#export');
    assert.equal(await $('#export-form input:checked').getAttribute('value'),'filtered');
    const download=page.waitForEvent('download');await click('#export-start');await download;
    assert.deepEqual(exports[0],{revision,employees:[A,C]});
    await $('#level').selectOption('');
    await click('#list tr:first-child button:first-child');
    assert.equal(await $('#target-tags button').count(),2);
    assert((await $('#known-people').innerText()).includes('测试甲'));
    await click('#apply');assert((await $('#error').innerText()).includes('未改变'));
    await fill('#target-query','无匹配内容');
    assert.equal(await $('#target-tags button').count(),2);
    await click('#target-tags button:first-child');
    await fill('#target-query','测试二部 策划');
    await scope('target',Y);
    await click('#apply');
    assert.equal(await $('#preview .scope-list span').count(),4);
    await click('#back');assert.equal(await $('#target-tags button').count(),2);
    await click('#apply');await confirm();
    assert.deepEqual(calls[0],{revision,action:'change',employees:[A],scopes:[X,Y]});
    assert(await $('#name-warning').isHidden());
    await click('#add');await fill('#ids',D.toLowerCase()+'，'+D);
    assert(await $('#known-people').isHidden());
    await click('#apply');assert((await $('#error').innerText()).includes('至少'));
    await scope('target','s02');await scope('target',Z);
    await assertFit('#dialog');await assertFit('#target-tags');
    await click('#apply');await assertFit('#confirm .table');
    assert.equal(await $('#preview td:nth-child(2)').innerText(),'');
    await confirm();
    assert.deepEqual(calls[1],{revision,action:'add',employees:[D],scopes:['s02',Z]});
    await click('#pick-'+A);await click('#pick-'+B);await click('#change');
    assert((await $('#replacement').innerText()).includes('替换'));
    assert.equal(await $('#target-tags button').count(),0);
    await scope('target',X);await scope('target',Y);await click('#apply');
    assert((await $('#confirm-label').innerText()).includes('略过 1 人'));
    assert.equal(await $('#preview tr').count(),1);
    await confirm();
    assert.deepEqual(calls[2],{revision,action:'change',employees:[B],scopes:[X,Y]});
    await click('#pick-'+A);await click('#pick-'+B);await click('#change');
    assert.equal(await $('#target-tags button').count(),2);
    await scope('target','s02');await click('#apply');await confirm();
    assert.deepEqual(calls[3],{revision,action:'change',employees:[A,B],scopes:['s02',X,Y]});
    await click('#list tr:last-child button:last-child');await click('#apply');await confirm();
    assert.deepEqual(calls[4],{revision,action:'remove',employees:[D],scope:''});
    conflict=true;
    await click('#list tr:first-child button:last-child');await click('#apply');await confirm();
    await $('#notice').waitFor();assert((await $('#notice').innerText()).includes('重新选择'));
    assert.equal(await $('#list tr').count(),3);
  }
  assert.deepEqual(errors,[]);
  await page.close();
  return {width,mode,calls:calls.length,exportRequests:exports.length,errors:0};
}
async function exportChecks(browser){
  const page=await browser.newPage({acceptDownloads:true,serviceWorkers:'block'});
  page.setDefaultTimeout(4000);
  const definitions=Array.from({length:296},(_,i)=>({id:'d'+i.toString(16).padStart(16,'0'),name:'测试 / 部门 '+i}));
  const active={revision,scopes:definitions,grants:[],multiEnabled:true};
  const requests=[],downloads=[],errors=[],checks=[];
  let headers;
  page.on('pageerror',()=>errors.push('runtime'));
  page.on('download',d=>downloads.push(d));
  await page.route('**/*',route=>{
    const r=route.request();
    if(r.url()===origin)return route.fulfill({body:html,headers:{'content-security-policy':csp,'content-type':'text/html;charset=utf-8'}});
    if(r.url()===origin+'state')return route.fulfill({json:active});
    if(r.url()===origin+'export'&&r.method()==='POST'){
      requests.push(r.postDataJSON());
      return route.fulfill({body:'SYNTHETIC',headers});
    }
    errors.push('unexpected route');return route.abort();
  });
  // Header contract tests use a stub payload. Workbook contents are checked separately by the server tests.
  const cases=[
    ['254 scopes',254,1,'1','1',true],
    ['255 scopes',255,1,'1','2',true],
    ['296 scopes each',296,2,'2','4',true],
    ['regular multi-person',2,3,'3','3',true],
    ['legacy matched',2,2,null,'2',true],
    ['legacy split',255,1,null,'2',false],
    ['headcount mismatch',2,2,'1','2',false],
    ['fewer rows than people',2,2,'2','1',false],
    ['missing rows',2,2,'2',null,false],
    ['malformed rows',2,1,'1','2.0',false],
    ['unsafe row number',2,1,'1','9007199254740992',false],
    ['invalid headcount',2,1,'01','1',false],
    ['empty headcount',2,1,'','1',false]
  ];
  for(const [label,size,people,employees,rows,ok] of cases){
    const codes=[A,B,C].slice(0,people);
    const selected=definitions.slice(0,size).map(s=>s.id);
    active.grants=codes.map(employee=>({employee,scope:selected[0],scopes:selected}));
    headers={'content-type':mime};
    if(employees!==null)headers['x-maimi-employee-count']=employees;
    if(rows!==null)headers['x-maimi-row-count']=rows;
    await page.goto(origin);
    await page.locator('#all').check();
    await page.click('#export');
    const before=downloads.length;
    const event=ok?page.waitForEvent('download'):null;
    await page.click('#export-start');
    if(ok){
      const doc=await event;
      assert.equal(await doc.failure(),null,label);
      assert(doc.suggestedFilename().includes('-'+people+'人-'),label);
      await page.locator('#export-dialog').waitFor({state:'hidden'});
    }else{
      await page.locator('#export-error').waitFor();
      assert(await page.locator('#export-dialog').isVisible(),label);
    }
    assert.deepEqual(requests.pop(),{revision,employees:codes},label);
    assert.equal(downloads.length-before,Number(ok),label);
    checks.push({label,download:ok});
  }
  assert.equal(downloads.length,cases.filter(row=>row.at(-1)).length);
  assert.deepEqual(errors,[]);
  await page.close();
  return checks;
}
(async()=>{
 const options=process.env.BROWSER_CHANNEL?{channel:process.env.BROWSER_CHANNEL}:{};
 const browser=await chromium.launch({...options,headless:true,args:['--disable-background-networking','--disable-sync']});
 try{
   const runs=[];
   for(const [width,mode] of [[1366,'multi'],[375,'multi'],[320,'multi'],[1366,'legacy'],[375,'off']])runs.push(await test(browser,width,mode));
   const exportCases=await exportChecks(browser);
   console.log(JSON.stringify({exportCases,browser:browser.version(),template:require('node:crypto').createHash('sha256').update(html).digest('hex'),synthetic:true,runs}));
 }finally{await browser.close()}
})().catch(e=>{console.error(e.stack.slice(0,1150));process.exitCode=1});
