// Offline browser contract. No account, backend, model or desktop client needed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const read = file => fs.readFileSync(path.resolve(__dirname, '../gateway/app', file), 'utf8');
const draft = read('browser_draft.js');
const entry = read('personal_cloud_queue.py').split('ENTRY_SCRIPT = r"""')[1].split('"""')[0];
const text = '请整理原文\n第二行 😀 <b>文字</b>\n';
const origin = 'https://draft.invalid';

function fakeComposer(scenario) {
  const editor = document.querySelector('[data-composer-input]');
  const state = {phase:'plain', draft:scenario === 'existing' ? '已有内容' : '',
    draftRev:0, attachmentIds:scenario === 'attached' ? ['file'] : []};
  window.result = {state, writes:0};
  const input = {
    state:{getSnapshot:() => state},
    editor:{getRootElement:() => editor, isEditable:() => true, isComposing:() => false},
    actions:{
      captureInsertion:() => ({start:0, end:0, draftRev:state.draftRev}),
      insertText(value, span) {
        if (span.draftRev !== state.draftRev || state.draft || state.attachmentIds.length) return false;
        window.result.writes++;
        state.draft = value;
        state.draftRev++;
        return true;
      }
    }
  };
  const services = {
    sessions:{scope:() => ctx, list:{getSnapshot:() => ({byId:{first:{id:'first', blank:scenario === 'fresh'}}})}},
    conversation:{input:{for:() => input}}
  };
  const ctx = {get:key => services[key], inject:(_, install) => install(ctx), on() {}};
  window.__MEGMEET_ATTACH_CONNECTION_R90__(ctx);
}

async function run(browser, name) {
  const context = await browser.newContext({offline:true, serviceWorkers:'block'});
  try {
    const page = await context.newPage();
    page.setDefaultTimeout(4000);
    const errors = [];
    page.on('pageerror', err => errors.push(err.message));
    let unlock, reads = 0;
    const gate = new Promise(resolve => { unlock = resolve; });
    const html = (body, offer=true) => ({contentType:'text/html; charset=utf-8',
      body:(offer ? '<html data-maimi-draft="test">' : '<html>') + '<body>' + body});
    await context.route('**/*', async route => {
      const request = route.request(), url = new URL(request.url());
      if (url.origin !== origin || decodeURIComponent(request.url()).includes('整理') ||
          request.postData()?.includes('整理')) throw Error('Unexpected traffic');
      switch (url.pathname) {
        case '/maimi/web/':
          return route.fulfill(html('<main class="opening"><div class="panel"><p id="state"></p>' +
            '<button id="retry"></button><a id="login"></a></div></main><script>' + draft + entry + '</script>',
            name !== 'receive-only' && !url.search));
        case '/v1/personal-cloud/open':
          await gate;
          return route.fulfill({status:name === '401' ? 401 : 200, json:{workspace_id:'one',native_workspace_id:'two'}});
        case '/v1/personal-cloud/web/session':
          reads++;
          assert.equal(request.headers()['x-maimi-draft'], 'test');
          if (name === 'old-key') return route.fulfill({json:{client:'web', mode:'cloud', user:{}}});
          return route.fulfill({json:{key:Buffer.alloc(32, name === 'switched' && reads > 1 ? 2 : 1).toString('base64')}});
        case '/maimi/web/chat':
          // Playwright does not route subsequent HTTP redirect hops offline.
          // Emulate the fragment-preserving host recovery navigation instead.
          if (name === 'recover' && !url.search)
            return route.fulfill(html("<script>location.replace('/maimi/web/?recover=1'+location.hash)</script>"));
          return route.fulfill(html('<main data-conversation-variant="main" data-content-phase="hero" data-conversation-session="first">' +
            '<div data-composer-seat><div contenteditable="true" data-composer-input role="textbox"></div></div></main>' +
            '<script>window.__MEGMEET_ATTACH_CONNECTION_R90__=()=>{};window.__MEGMEET_CLOUD_RECOVERY__={readyForTyping:()=>true};' +
            draft + '\n(' + fakeComposer.toString() + ')(' + JSON.stringify(name) + ')</script>'));
        default: errors.push(url.pathname); return route.abort();
      }
    });
    await page.goto(origin+'/maimi/web/');
    const field = page.locator('#draft-message');
    const withoutDraft = ['none', 'receive-only'].includes(name);
    if (name === 'receive-only') assert.equal(await field.count(), 0);
    if (!withoutDraft) {
      await field.fill(text);
      if (name === 'ime') await field.dispatchEvent('compositionstart');
    }
    assert.equal(reads, 0);
    unlock();
    if (name === '401') {
      await page.getByText(/请先复制草稿/).waitFor();
      assert.equal(await field.inputValue(), text);
      assert.equal(reads, 0);
      return;
    }
    if (!withoutDraft) {
      const enter = page.getByText('带草稿进入');
      await enter.waitFor();
      if (name === 'ime') {
        assert(await enter.isDisabled());
        await field.dispatchEvent('compositionend');
      }
      await enter.click();
    }
    if (name === 'old-key') {
      await page.getByText(/暂时无法带入/).waitFor();
      assert.equal(await field.inputValue(), text);
      assert.equal(page.url(), origin+'/maimi/web/');
      assert.equal(await page.evaluate(() => sessionStorage.getItem('maimi.waiting-draft.v1')), null);
      assert.equal(reads, 1);
      return;
    }
    await page.waitForURL(origin+'/maimi/web/chat'+(name === 'recover' ? '?recover=1' : ''));
    if (name === 'switched') {
      await page.getByText('重新核对').waitFor();
      assert.equal(await page.getByLabel('草稿预览').inputValue(), '');
    } else if (!withoutDraft && name !== 'fresh') {
      await page.waitForFunction(value => document.querySelector('textarea')?.value === value, text);
      const insert = page.getByText('填入当前对话');
      if (['existing','attached'].includes(name)) assert(await insert.isHidden());
      if (name === 'cancel') await page.keyboard.press('Escape');
      if (name === 'ime') await insert.evaluate(button => { button.click(); button.click(); });
    }
    const applied = ['ime','fresh'].includes(name);
    if (applied) await page.waitForFunction(() => window.result.writes === 1);
    const result = await page.evaluate(() => window.result);
    assert.equal(result.state.draft, applied ? text : name === 'existing' ? '已有内容' : '');
    assert.equal(result.writes, applied ? 1 : 0);
    assert.equal(result.state.attachmentIds.length, name === 'attached' ? 1 : 0);
    if (withoutDraft) assert.equal(reads, 0);
    if (name === 'recover') assert.equal(reads, 2);
    assert.equal(await page.evaluate(() => sessionStorage.getItem('maimi.waiting-draft.v1')), null);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

(async () => {
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROME_PATH,
    args:['--disable-background-networking']});
  try {
    for (const name of ['none','401','fresh','ime','cancel','existing','attached','switched',
      'receive-only','old-key','recover']) await run(browser,name);
  } finally {
    await browser.close();
  }
})().catch(err => { console.error(err); process.exitCode = 1; });
