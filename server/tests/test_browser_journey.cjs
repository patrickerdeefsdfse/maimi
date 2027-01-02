// Local browser regression. Uses actual gateway entry, editor and recovery code,
// with a synthetic admission and editor. No IAM, account, model or network required.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const read = name => fs.readFileSync(path.resolve(__dirname, '../gateway/app', name), 'utf8');
const html = read('portal_theme/landing_html.html');
const entry = read('personal_cloud_queue.py').split('ENTRY_SCRIPT = r"""')[1].split('"""')[0];
const recovery = read('cloud_session.js').split('(function installWebSession(){')[0];
const tags = scripts => scripts.map(s => '<script>' + s + '</script>').join('');
const journey = read('browser_journey.js');
const landing = html.replace(/<script\b.*?<\/script>/gs, '').replace('</body>', tags([read('portal_theme/home.js')])+'</body>');
const waiting = read('portal_theme/waiting_html.html').replace('<html ', '<html data-maimi-draft="fixture" ')
  .replace(/<script\b.*?<\/script>/gs, '').replace('</body>', tags([journey, read('browser_entry_timing.js'), read('browser_draft.js'),entry])+'</body>');
const chat = '<div data-composer-seat><div role=textbox contenteditable=true data-composer-input style="height:64px"></div></div>' +
  tags([recovery, 'window.headers=[];window.phase="connecting";'+
    'const rec=window.__MEGMEET_CLOUD_RECOVERY__=__MEGMEET_CREATE_CLOUD_RECOVERY__({'+
    'request:async(_,init)=>{headers.push(init.headers);return {ok:true,status:200,json:async()=>({})}},'+
    'presenceURL:"presence",clientId:"fixture"});rec.attachNative({getState:()=>phase,getGeneration:()=>1,subscribe:()=>()=>{}});',
    journey, read('browser_editor_timing.js')]);
async function run() {
  const browser = await chromium.launch({executablePath:process.env.CHROME_PATH});
  try {
    for (const mode of ['cold','resume','iam','failed','storage','hidden']) {
      const page = await browser.newPage();
      const errors=[];
      page.on('pageerror', e=>errors.push(e.message));
      page.setDefaultTimeout(5000);
      page.setDefaultNavigationTimeout(15000);
      let calls=0, redirected=false;
      await page.route('**/*', async route => {
        const url = new URL(route.request().url());
        if (url.origin !== 'https://app.invalid') return route.abort();
        const pageBody = body => route.fulfill({contentType:'text/html; charset=utf-8',body});
        if (url.pathname === '/maimi/') return pageBody(landing);
        if (url.pathname === '/maimi/web/') {
          if (mode === 'iam' && !redirected) {
            redirected=true;
            return route.fulfill({status:303,headers:{location:'/maimi/web/#maimi-workspace-return'}});
          }
          return pageBody(waiting);
        }
        if (url.pathname === '/v1/personal-cloud/open') {
          calls++;
          await new Promise(r=>setTimeout(r,160));
          const headers={'X-Megmeet-Entry-Mode':mode==='cold' && calls===1?'cold':'resume'};
          if (mode==='failed') return route.fulfill({status:403,json:{}});
          if (mode==='cold' && calls===1) return route.fulfill({status:202,headers,json:{status:'starting',phase:'preparing',retry_after:1}});
          return route.fulfill({status:200,headers,json:{workspace_id:'fixture',native_workspace_id:'fixture'}});
        }
        if (url.pathname === '/maimi/web/chat') return pageBody(chat);
        return route.fulfill({status:204});
      });
      if (mode==='storage') await page.addInitScript(()=>{Storage.prototype.setItem=()=>{throw Error('storage disabled');};});
      await page.goto('https://app.invalid/maimi/');
      assert.equal(calls,0);
      await page.locator('#start').click({timeout:15000});
      if (mode==='failed') {
        await page.waitForFunction(()=>window.__MAIMI_ENTRY_PHASES__?.getSnapshot().outcome==='failure');
        assert.ok(await page.evaluate(()=>window.__MAIMI_ENTRY_PHASES__.getSnapshot().stopped_ms>0));
      } else {
        await page.waitForURL('**/maimi/web/chat*');
        if (mode==='hidden') await page.evaluate(()=>{
          Object.defineProperty(document,'hidden',{configurable:true,value:true});
          document.dispatchEvent(new Event('visibilitychange'));
          Object.defineProperty(document,'hidden',{configurable:true,value:false});
          document.dispatchEvent(new Event('visibilitychange'));
        });
        assert.equal(await page.evaluate(()=>window.__MAIMI_ENTRY_PHASES__.getSnapshot().ready_ms),null);
        await page.evaluate(()=>{phase='connected';});
        await page.waitForFunction(()=>['ready','hidden','none'].includes(window.__MAIMI_ENTRY_PHASES__.getSnapshot().outcome));
        const data=await page.evaluate(async()=>{
          rec.visibility();
          await new Promise(r=>setTimeout(r,50));
          rec.visibility();
          return {samples:headers.filter(h=>h['X-Maimi-Entry-Phases']),snap:window.__MAIMI_ENTRY_PHASES__.getSnapshot()};
        });
        if (mode==='storage'||mode==='hidden') assert.equal(data.samples.length,0);
        else {
          assert.equal(data.samples.length,1);
          const snap=data.snap;
          assert.equal(snap.outcome,'ready');
          assert.ok(Number.isInteger(snap.draft_ms) && snap.draft_ms<=snap.open_ms && snap.open_ms<=snap.ready_ms);
          assert.equal(data.samples[0]['X-Maimi-Entry-Phases'],['v1',mode,snap.draft_ms,snap.open_ms,snap.ready_ms].join(','));
          assert.ok(data.samples[0][mode==='iam'?'X-Maimi-Editor-Ms':'X-Maimi-Workspace-Editor-Ms']);
        }
      }
      assert.deepEqual(errors,[]);
      console.log('PASS',mode,await page.evaluate(()=>window.__MAIMI_ENTRY_PHASES__.getSnapshot()));
      await page.close();
    }
  } finally { await browser.close(); }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
