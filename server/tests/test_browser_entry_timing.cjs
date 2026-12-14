// Offline Chromium test. Set CHROME_PATH when using a preinstalled company browser.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const {chromium} = require('playwright');
const directory = process.env.MAIMI_TIMING_SOURCE || path.resolve(__dirname, '../gateway/app');
const source = name => fs.readFileSync(path.join(directory, name), 'utf8');
const entry = source('browser_entry_timing.js');
const chat = source('browser_editor_timing.js');
const session = source('cloud_session.js');
const recovery = session.slice(0, session.indexOf('(function installWebSession(){'));
assert(recovery.includes('readyForTyping:'));
const server = http.createServer((req,res) => {
  const p = new URL(req.url, 'http://localhost').pathname;
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('Content-Type', 'text/html');
  if (p === '/maimi/') return res.end('<a href="/maimi/web/">Open workspace</a>');
  if (p === '/callback') { res.writeHead(303,{Location:'/maimi/web/#maimi-workspace-return'}); return res.end(); }
  if (p === '/maimi/web/') return res.end('<script>'+entry+'</script><button onclick="location.replace(\'/maimi/web/chat\'+maimiLoginEditorHandoff())">Enter</button>');
  if (p === '/maimi/web/chat') return res.end(
    '<style>[role=textbox]{width:180px;height:50px}#overlay{position:fixed;inset:0;z-index:5}</style>'+
    '<div data-composer-seat><div data-composer-input role=textbox contenteditable=true></div></div><div id=overlay></div><script>'+
    recovery + `;window.events=[];window.phase='connecting';window.__MEGMEET_CLOUD_RECOVERY__=__MEGMEET_CREATE_CLOUD_RECOVERY__({
      request:async(_,init)=>{events.push(init.headers);return {ok:true,status:200,json:async()=>({})}},
      presenceURL:'presence',clientId:'synthetic'});__MEGMEET_CLOUD_RECOVERY__.attachNative({
      getState:()=>phase,getGeneration:()=>1,subscribe:()=>()=>{}});` + chat + '</script>');
  res.statusCode=404;res.end();
});
async function run() {
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const origin='http://127.0.0.1:'+server.address().port;
  const browser=await chromium.launch({executablePath:process.env.CHROME_PATH,args:['--no-proxy-server']});
  const counts={};
  try {
    for (const [label, start, legacy] of [
      ['direct_iam','/callback',false],['ordinary_home','/maimi/',false],
      ['direct_iam_legacy','/callback',true],['ordinary_home_legacy','/maimi/',true],
      ['recovery','/maimi/web/?recover=1',true], ['direct','/maimi/web/chat',false],
      ['reload','/maimi/web/chat',false], ['resume','/callback',false],
      ['no_storage','/callback',false]]) {
      const pg=await browser.newPage();
      try {
        if (legacy) await pg.addInitScript(()=>{Element.prototype.checkVisibility=undefined;});
        if (label==='no_storage') await pg.addInitScript(()=>{Storage.prototype.setItem=()=>{throw new Error('storage unavailable')}});
        const errors=[];pg.on('pageerror',e=>errors.push(e.message));
        await pg.goto(origin+start);
        if (start==='/maimi/') await pg.getByRole('link').click();
        if (start!=='/maimi/web/chat') await pg.getByRole('button').click();
        await pg.waitForURL('**/maimi/web/chat*');
        if (label==='reload') await pg.reload();
        if (label==='resume') await pg.evaluate(()=>{
          for (const hidden of [true,false]) {
            Object.defineProperty(document,'hidden',{configurable:true,value:hidden});
            document.dispatchEvent(new Event('visibilitychange'));
          }
        });
        async function ping() {
          await pg.evaluate(()=>__MEGMEET_CLOUD_RECOVERY__.visibility());
          await pg.waitForTimeout(45);
          return pg.evaluate(()=>events.flatMap(h=>Object.entries(h).filter(([k])=>/^X-Maimi-/.test(k))));
        }
        await pg.waitForTimeout(200);assert.equal((await ping()).length,0);
        await pg.evaluate(()=>phase='connected');
        await pg.waitForTimeout(200);assert.equal((await ping()).length,0);
        await pg.evaluate(()=>{document.querySelector('[data-composer-seat]').style.opacity='0';document.querySelector('#overlay').remove();});
        await pg.waitForTimeout(200);assert.equal((await ping()).length,0);
        await pg.locator('[data-composer-seat]').evaluate(el=>el.style.opacity='1');
        await pg.waitForTimeout(350);
        const events=await ping();
        counts[label]=events.length ? events[0][0] : null;
        assert.equal((await ping()).length,events.length);
        assert.deepEqual(errors,[]);
      } finally { await pg.close(); }
    }
    const expected = process.env.MAIMI_TIMING_BASELINE ? {
      direct_iam:'X-Maimi-Editor-Ms',ordinary_home:null,direct_iam_legacy:null,ordinary_home_legacy:null,
      recovery:null,direct:null,reload:null,resume:null,no_storage:null
    } : {
      direct_iam:'X-Maimi-Editor-Ms',ordinary_home:'X-Maimi-Workspace-Editor-Ms',
      direct_iam_legacy:'X-Maimi-Editor-Ms',ordinary_home_legacy:'X-Maimi-Workspace-Editor-Ms',
      recovery:'X-Maimi-Chat-Editor-Ms',direct:'X-Maimi-Chat-Editor-Ms',reload:'X-Maimi-Reload-Editor-Ms',
      resume:'X-Maimi-Resume-Editor-Ms',no_storage:'X-Maimi-Chat-Editor-Ms'
    };
    assert.deepEqual(counts,expected);
    console.log(JSON.stringify({counts,overlaid_hidden_disconnected_excluded:true,one_sample_per_open:true}));
  } finally { await browser.close();server.close(); }
}
run().catch(e=>{console.error(e);server.close();process.exitCode=1;});
