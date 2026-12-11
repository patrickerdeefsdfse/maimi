const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = name => fs.readFileSync(path.join(__dirname, '../gateway/app', name), 'utf8');
const flush = () => new Promise(resolve => setImmediate(resolve));
function events(target = {}) {
  const listeners = new Map();
  target.addEventListener = (name, fn) => {
    if (!listeners.has(name)) listeners.set(name, []);
    listeners.get(name).push(fn);
  };
  target.dispatchEvent = event => {
    for (const fn of listeners.get(event.type) || []) fn(event);
  };
  return target;
}
function element(tag) {
  return events({tag, style:{}, children:[], setAttribute() {}, focus() {}, showModal() {},
    append(...nodes) { for (const node of nodes) { node.parent = this; this.children.push(node); } },
    remove() { this.parent.children = this.parent.children.filter(node => node !== this); },
    replaceChildren() { this.children = []; }});
}
async function browser() {
  const calls = [], navigation = [], timers = new Map();
  const server = {open:200, presence:200, iam:200};
  const document = events({readyState:'complete', hidden:false, body:element('body'),
    querySelectorAll() { return []; }, createElement:element});
  let next = 0;
  const window = events({document, navigator:{onLine:true},
    location:{origin:'https://example.test',href:'https://example.test/maimi/web/chat',pathname:'/maimi/web/chat',
      assign: url => navigation.push(url), replace: url => navigation.push(url)},
    crypto:{randomUUID:()=>'synthetic'}, AbortController, AbortSignal, Event, Response, URL, performance,
    setTimeout(fn,ms) { const id=++next; timers.set(id,{fn,ms}); return id; },
    clearTimeout(id) { timers.delete(id); }, setInterval() { return ++next; }, clearInterval() {},
    async fetch(url, init) {
      calls.push([url, init?.method || 'GET']);
      if (url === '/v1/personal-cloud/open') return Response.json({}, {status:server.open});
      if (url === '/v1/personal-cloud/presence') return Response.json(
        server.presence === 409 ? {detail:'personal_cloud_open_required'} : {busy:false}, {status:server.presence});
      if (url === '/v1/iam/web-activity') return Response.json({remaining_seconds:7200}, {status:server.iam});
      throw Error('Unexpected request '+url);
    }});
  window.window=window;
  vm.createContext(window);
  vm.runInContext(source('cloud_session.js'),window);
  vm.runInContext(source('web_idle.js'),window);
  await flush();
  return {window, document, calls, server, navigation, recovery:window.__MEGMEET_CLOUD_RECOVERY__,
    notice:()=>document.body.children.find(node=>node.id==='maimi-workspace-recovery'),
    async advance(ms) {
      for(const [id,timer] of [...timers]) if(timer.ms===ms) {timers.delete(id);timer.fn();}
      await flush();
    }};
}
const native = state => ({getState:()=>state.current, getGeneration:()=>1,
  subscribe: fn=>{state.update=fn;return ()=>{};}, reconnect() {}});

test('terminal failure displays a single polite retry and manual recovery preserves the page', async () => {
  const b=await browser();
  const state={current:'connected'};
  b.recovery.attachNative(native(state));
  b.server.open=503;
  await b.recovery.recover('manual');
  assert.equal(b.notice(),undefined);
  await b.advance(5000);
  await b.advance(5000);
  assert.equal(b.recovery.getSnapshot().status,'recovery_failed');
  assert.equal(b.notice().children[1].textContent,'重新连接');
  const openCount=b.calls.filter(([url])=>url==='/v1/personal-cloud/open').length;
  b.server.open=200;
  b.notice().children[1].onclick();
  await flush();
  assert.equal(b.calls.filter(([url])=>url==='/v1/personal-cloud/open').length, openCount+1);
  assert.equal(b.recovery.getSnapshot().status,'ready');
  assert.equal(b.notice(),undefined);
  assert.deepEqual(b.navigation,[]);
});

test('only an attempted recovery reports a missing native adapter or a timed-out native connection',async()=>{
  const b=await browser();
  b.recovery.adapterUnavailable();
  assert.equal(b.notice(),undefined);
  await b.recovery.recover('manual');
  assert.equal(b.recovery.getSnapshot().status,'transport_unavailable');
  assert.ok(b.notice());
  const state={current:'disconnected'};
  b.recovery.attachNative(native(state));
  b.notice().children[1].onclick();
  await flush();
  assert.equal(b.notice(),undefined);
  await b.advance(30000);
  assert.equal(b.recovery.getSnapshot().status,'refresh_waiting');
  assert.ok(b.notice());
  state.current='connected';state.update();
  assert.equal(b.notice(),undefined);
});

test('offline, normal idle release and confirmed IAM expiration do not show the recovery notice or navigate',async()=>{
  const b=await browser();
  b.window.navigator.onLine=false;
  b.window.dispatchEvent(new Event('offline'));
  assert.equal(b.notice(),undefined);
  b.server.presence=409;
  b.window.navigator.onLine=true;
  b.window.dispatchEvent(new Event('online'));
  await flush();
  assert.equal(b.recovery.getSnapshot().status,'idle_released');
  assert.equal(b.notice(),undefined);
  b.server.iam=401;
  await b.advance(7200000);
  assert.equal(b.recovery.getSnapshot().status,'expired');
  assert.equal(b.notice(),undefined);
  assert.deepEqual(b.navigation,[]);
  assert.equal(b.calls.some(([url])=>url.includes('/login') || url.includes('/prompt')),false);
});
