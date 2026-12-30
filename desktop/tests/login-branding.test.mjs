import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {setImmediate as tick} from 'node:timers/promises';

const renderer = ext => readFileSync(new URL('../shell/renderer/company-login.' + ext, import.meta.url), 'utf8');
const source = renderer('js');
const html = renderer('html');
const css = renderer('css');

test('the visual relay is local, optional and cannot delay sign-in', () => {
  assert.match(html, /class="wordmark" src="megmeet-wordmark\.svg" width="144" height="14"/);
  assert.match(html, /default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self';/);
  assert.match(html, /id="detail" role="status"/);
  assert.match(html, /<progress aria-labelledby="title" id="progress" hidden>/);
  assert.match(html, /<ol id="stages" aria-label="启动进度" hidden>/);
  assert.match(css, /@media \(prefers-reduced-motion: no-preference\) and \(forced-colors: none\)/);
  assert.doesNotMatch(html + css, /https?:\/\/|<video|<audio|<iframe/);
  assert.doesNotMatch(source, /animationend|transitionend|setTimeout|requestAnimationFrame|\.decode\(/);
});

test('the visible step follows sign-in and recovery, without assuming successful model authorization', async () => {
  const ui = new Map();
  for (const [, id] of html.matchAll(/ id="([^"]+)"/g)) {
    assert.ok(!ui.has(id));
    ui.set(id, {
      addEventListener() {}, showModal() { this.open = true; }, close() { this.open = false; }
    });
  }
  const element = id => ui.get(id);
  let state, refresh;
  const entry = {
    action: async verb => { assert.equal(verb, 'state'); return state; },
    onChange(fn) { refresh = fn; },
  };
  runInNewContext(source, {
    window: {maimiEntry: entry}, URL,
    document: {getElementById: element},
    location: {href: 'dsh-app://shell/company-login.html?state=waiting'},
  });
  await tick();
  async function step(next, current) {
    state = next;
    refresh();
    await tick();
    assert.equal(element('stages').hidden, !current);
    const active = [...ui.keys()].filter(id => element(id).ariaCurrent === 'step');
    assert.deepEqual(active, current ? [current] : []);
  }
  await step({code: 'ABCD-1234', needsConfirmation: true}, 'identity');
  assert.equal(element('confirmation').open, true);
  assert.doesNotMatch(element('detail').textContent, /代理/);
  await step({code: 'ABCD-1234', needsConfirmation: false}, 'identity');
  assert.match(element('detail').textContent, /核对验证码.*若页面无法打开.*IT.*代理/);
  await step({code: 'ABCD-1234', needsConfirmation: true}, 'identity');
  await step({preparation: 'models'}, 'catalog');
  assert.equal(element('confirmation').open, false);
  assert.equal(element('code').textContent, '');
  await step({preparation: 'models', catalog: {id: 4, problem: 'denied'}}, null);
  assert.ok(!element('switch-account').hidden && !element('retry').hidden);
  await step({preparation: 'switching'}, null);
  await step({preparation: 'models'}, 'catalog');
  await step({preparation: 'workspace', workspaceStage: 'workspace-plugins'}, 'workspace');
  assert.equal(element('detail').textContent, '正在加载插件与会话。');
  await step({preparation: 'workspace', workspaceStage: 'workspace-services'}, 'workspace');
  assert.equal(element('detail').textContent, '正在准备企业工具。');
});

test('connection guidance appears on an unavailable sign-in page, without changing proxy settings or retrying', () => {
  for (const phase of ['unavailable', 'cancelled', 'expired']) {
    const ui = new Map([...html.matchAll(/ id="([^"]+)"/g)].map(([, id]) => [id, {addEventListener() {}}]));
    const calls = [];
    runInNewContext(source, {
      window: {maimiEntry: {action(name) { calls.push(name); }, onChange() {}}}, URL,
      document: {getElementById: id => ui.get(id)},
      location: {href: 'dsh-app://shell/company-login.html?state=' + phase},
    });
    assert.equal(ui.get('retry').hidden, false);
    assert.equal(/IT.*代理/.test(ui.get('detail').textContent), phase === 'unavailable');
    assert.deepEqual(calls, []);
  }
});

test('environment check on login failure is manual, coalesces clicks and leaves the original error intact',async()=>{
  const actions=[];
  const listeners={};
  const ui=new Map([...html.matchAll(/ id="([^"]+)"/g)].map(([,id])=>[id,{addEventListener(event,fn){ listeners[id+event]=fn; }}]));
  let done;
  runInNewContext(source,{
    window:{maimiEntry:{action(name){actions.push(name);return new Promise(resolve=>{done=resolve;});},onChange(){}}},
    URL,document:{getElementById:id=>ui.get(id)},location:{href:'dsh-app://shell/company-login.html?state=login-service'},
  });
  const detail=ui.get('detail').textContent;
  assert.match(detail,/L7/);
  assert.deepEqual(actions,[]);
  const pending=listeners.diagnoseclick();
  await listeners.diagnoseclick();
  assert.deepEqual(actions,['diagnose']);
  done();
  await pending;
  assert.equal(ui.get('diagnose').disabled,false);
  assert.equal(ui.get('detail').textContent,detail);
  assert.equal(ui.get('retry').hidden,false);
});
