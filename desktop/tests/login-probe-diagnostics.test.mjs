// No Electron, device, network, account files or OS clipboard. Exercise the actual
// failure-handler and diagnostic-summary statements in an isolated JS context.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {createRequire, stripTypeScriptTypes} from 'node:module';
import {resolve} from 'node:path';

const load = path => readFileSync(resolve(import.meta.dirname, '../shell', path), 'utf8');
const auth = load('maimi/company-auth/auth.cjs');
const session = load('maimi/company-desktop-session.mjs');
const main = load('src/main.ts');
const html = load('renderer/company-login.html');
const renderer = load('renderer/company-login.js');
const require = createRequire(import.meta.url);
const site = 'https://desktop.example.invalid';
const A = 'a'.repeat(32), B = 'b'.repeat(32);
const sensitive = 'OMIT_FIXTURE_TEXT';
const reject = (status, trace, content='application/json') => async () => new Response(
  JSON.stringify({detail:sensitive}), {status, headers:{'Content-Type':content,
  ...(trace ? {'X-Maimi-Trace-Id':trace} : {})}});
const ok = async () => Response.json({protocol:1,remembered_login:true});
const offline = async () => { throw TypeError('fetch failed'); };
function fixture(primary, system=offline, deadline) {
  const calls = [];
  const request = (name, handler) => async (url, options) => {
    assert.equal(url,site+'/v1/desktop/auth/session?capabilities=remembered-login-v1');
    assert.equal(options.method,'GET');
    assert.equal(options.credentials,'omit');
    assert.equal(options.redirect,'error');
    assert.equal(options.body,undefined);
    assert.equal(options.headers,undefined);
    calls.push(name);
    return handler(options.signal);
  };
  const localRequire = name => {
    if (name === './deployment.cjs') return {GATEWAY:site,MODE:'company'};
    if (name === 'electron') return {session:{fromPartition:()=>({fetch:request('system',system)})}};
    if (['node:timers/promises','node:crypto'].includes(name)) return require(name);
    throw Error('unexpected test module');
  };
  const clock = deadline ? {any:signals=>AbortSignal.any(signals),timeout:ms=>{
    assert.equal(ms,12000);return deadline.signal;}} : AbortSignal;
  const module={exports:{}};
  runInNewContext(auth,{module,require:localRequire,process:{platform:'win32',versions:{electron:'fixture'},type:'browser'},
    fetch:request('primary',primary),URL,AbortController,AbortSignal:clock});
  return {probe:module.exports.prepareGateway,calls};
}

async function failed(primary,system,expected,status,trace) {
  const {probe,calls}=fixture(primary,system);
  const error=await probe().then(()=>assert.fail('Unexpected login'),e=>e);
  assert.deepEqual(calls,['primary','system']);
  assert.equal(error.name,'CompanySignInError');
  assert.equal(error.message,expected);
  assert.equal(error.status,status);
  assert.equal(error.trace,trace);
  assert.deepEqual(Object.keys(error).sort(),['name',...(status?['status']:[]),...(trace?['trace']:[])]);
  assert.doesNotMatch(JSON.stringify(error), /OMIT_FIXTURE_TEXT|example\.invalid/);
  assert.equal(error.cause,undefined);
  return error;
}
test('rate limit outranks a service error regardless of transport, with its own trace',async()=>{
  await failed(reject(503,A),reject(429,B),'login-limit',429,B);
  await failed(reject(429,A),reject(503,B),'login-limit',429,A);
});
test('service failure outranks a proxy failure without mixing traces',async()=>{
  await failed(reject(407,A,'text/html'),reject(503,B),'login-service',503,B);
  await failed(reject(503),reject(407,B),'login-service',503);
});
test('a legacy response does not hide the actual service failure',async()=>{
  await failed(reject(404,A),reject(503,B),'login-service',503,B);
  await failed(reject(503,A),reject(401,B),'login-service',503,A);
});
test('same priority keeps the first route including an absent trace',async()=>{
  await failed(reject(502,A),reject(503,B),'login-service',502,A);
  await failed(reject(502),reject(503,B),'login-service',502);
});
test('proxy page status is useful, page text and incidental trace are not',async()=>{
  await failed(offline,reject(407,B,'text/html'),'login-proxy',407);
});
test('discard invalid traces, successful HTTP status, unrelated error fields and out of range statuses', async()=>{
  for(const trace of ['X'.repeat(32),A.slice(1),A+'b',A+','+B,sensitive])
    await failed(reject(503,trace),offline,'login-service',503);
  await failed(reject(200,A,'text/html'),offline,'login-service');
  await failed(async()=>({status:601,headers:new Headers({'X-Maimi-Trace-Id':A})}),offline,'login-service');
  await failed(async()=>{throw Object.assign(Error(sensitive),{status:503,trace:A});},offline,'login-service');
});
test('malformed legacy JSON retains the status without including content',async()=>{
  await failed(async()=>new Response('{',{status:403,headers:{'Content-Type':'application/json','X-Maimi-Trace-Id':B}}),
    offline,'login-service',403,B);
});
test('valid second route or legacy fallback still succeeds',async()=>{
  assert.equal(await fixture(reject(503,A),ok).probe(),true);
  assert.equal(await fixture(reject(401,A),offline).probe(),false);
});
test('transport timeout outranks offline, without an invented HTTP result',async()=>{
  const deadline=new AbortController();
  const {probe}=fixture(offline,async signal=>{
    deadline.abort(new DOMException('request timed out','TimeoutError'));signal.throwIfAborted();
  },deadline);
  await assert.rejects(probe(),e=>e.name==='CompanySignInError' && e.message==='login-timeout' &&
    e.status===undefined && e.trace===undefined);
});
test('a cancelled sign-in stays cancelled even after the first probe failed',async()=>{
  const cancel=new AbortController();
  const {probe}=fixture(reject(503,A),async signal=>{cancel.abort();signal.throwIfAborted();});
  await assert.rejects(probe(cancel.signal),e=>e===cancel.signal.reason);
  const stopped=fixture(offline);
  await assert.rejects(stopped.probe(cancel.signal),e=>e===cancel.signal.reason);
  assert.deepEqual(stopped.calls,[]);
});
function segment(first,last) {
  const start=main.indexOf(first),end=main.indexOf(last,start);
  assert.ok(start>=0 && end>start);
  return stripTypeScriptTypes(main.slice(start,end),{mode:'strip'});
}
test('manual login check preserves the original status and trace when the next probe has recovered',async()=>{
  const error=await failed(reject(407,A),reject(503,B),'login-service',503,B);
  assert.match(session,/if\(error\?\.name==='CompanySignInError'\)throw error/);
  const capture=segment('const phase = [\'cancelled\',\'expired\'','await navigateMain(\'dsh-app://shell/company-login.html?state=\'');
  const copy=segment("const detail = ['麦米桌面版 ' + app.getVersion(), loginDiagnostic",'} catch {');
  let copied, shown;
  const terminal={error,loginDiagnostic:'',app:{getVersion:()=> 'fixture'},check:'登录接口 · 可连接',startup:'',
    clipboard:{writeText:text=>{copied=text;}},show:async box=>{shown=box.detail;return {response:1};}};
  runInNewContext(capture,terminal);
  const listeners={},actions=[];
  const ui=new Map([...html.matchAll(/ id="([^"]+)"/g)].map(([,id])=>[id,{addEventListener(event,fn){listeners[id+event]=fn;}}]));
  runInNewContext(renderer,{
    window:{maimiEntry:{action(name){actions.push(name);return runInNewContext('(async()=>{'+copy+'})()',terminal);},onChange(){}}},
    document:{getElementById:id=>ui.get(id)},URL,location:{href:'dsh-app://shell/company-login.html?state='+error.message}});
  assert.deepEqual(actions,[]);
  assert.equal(copied,undefined);
  await listeners.diagnoseclick();
  assert.deepEqual(actions,['diagnose']);
  assert.equal(copied,shown);
  assert.match(copied,/上次启动 · login-service/);
  assert.ok(copied.includes('HTTP 503') && copied.includes('诊断码 '+B) && copied.includes('登录接口 · 可连接'));
  assert.ok(!copied.includes(A) && !copied.includes(sensitive) && !copied.includes('HTTP 407'));
  assert.match(ui.get('detail').textContent,/L7/);
});
