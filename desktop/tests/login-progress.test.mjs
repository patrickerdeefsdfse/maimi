import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {setImmediate as tick} from 'node:timers/promises';
import {test} from 'node:test';
import {runInNewContext} from 'node:vm';

const source = readFileSync(new URL('../shell/renderer/company-login.js', import.meta.url), 'utf8');

function fixture(phase = 'waiting', timers = {}, performance) {
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) {
      elements.set(id, {
        hidden: ['retry', 'switch-account', 'progress', 'code-area', 'duration', 'reopen'].includes(id),
        textContent: '', open: false,
        showModal() { this.open = true; },
        close() { this.open = false; },
        addEventListener(name, fn) { this[name] = fn; },
      });
    }
    return elements.get(id);
  }
  const stateRequests = [], actions = [];
  let notify;
  const entry = {
    onChange(fn) { notify = fn; },
    action(action, id) {
      if (action !== 'state') { actions.push([action, id]); return Promise.resolve(); }
      return new Promise(resolve => stateRequests.push(resolve));
    },
  };
  runInNewContext(source, {
    window: {maimiEntry: entry, ...timers}, performance, document: {getElementById: element}, URL,
    location: {href: 'dsh-app://shell/company-login.html?state=' + phase},
  });
  return {element, notify, stateRequests, actions, entry};
}

for (const [problem, title, button, expected] of [
  ['empty', '当前账号暂无可用模型', 'retry', 'retry-models'],
  ['denied', '当前账号没有模型访问权限', 'switch-account', 'switch-account'],
  ['unavailable', '暂时无法获取模型列表', 'retry', 'retry-models'],
]) {
  test('model prompt ' + problem + ' reports only the current choice and ignores repeated clicks', async () => {
    const {element, notify, stateRequests, actions} = fixture();
    stateRequests.shift()({preparation: 'models', catalog: {id: 12, problem}});
    await tick();
    assert.equal(element('title').textContent, title);
    assert.ok(element('progress').hidden && element('code-area').hidden);
    assert.ok(!element('retry').hidden && !element('switch-account').hidden);
    assert.equal(element('retry').textContent, '重新获取模型');
    await Promise.all([element(button).click(), element(button).click()]);
    assert.deepEqual(actions, [[expected, 12]]);
    notify();
    stateRequests.shift()({preparation: button === 'retry' ? 'models' : 'switching'});
    await tick();
    assert.ok(element('retry').hidden && element('switch-account').hidden);
    assert.ok(!element('progress').hidden);
  });
}

test('workspace preparation has a stable heading and only fixed stage details', async () => {
  const {element, notify, stateRequests} = fixture();
  stateRequests.shift()({preparation: 'workspace', workspaceStage: 'workspace-plugins'});
  await tick();
  assert.equal(element('title').textContent, '正在启动工作区');
  assert.equal(element('detail').textContent, '正在加载插件与会话。');
  notify();
  stateRequests.shift()({preparation: 'workspace', workspaceStage: 'unknown-detail'});
  await tick();
  assert.ok(!element('detail').textContent.includes('unknown-detail'));
});

test('confirmation ends when sign-in succeeds, even while the model list is pending', async () => {
  const {element, notify, stateRequests} = fixture();
  stateRequests.shift()({code: 'ABCD-0000', needsConfirmation: true});
  await tick();
  assert.ok(element('confirmation').open);
  assert.equal(element('confirm-code').textContent, 'ABCD-0000');
  notify();
  stateRequests.shift()({preparation: 'models'});
  await tick();
  assert.equal(element('title').textContent, '正在获取可用模型');
  assert.equal(element('code').textContent, '');
  assert.equal(element('confirm-code').textContent, '');
  assert.ok(element('code-area').hidden);
  assert.ok(!element('confirmation').open);
  assert.ok(!element('progress').hidden);
  notify();
  stateRequests.shift()({preparation: 'workspace'});
  await tick();
  assert.equal(element('title').textContent, '正在启动工作区');
  assert.ok(element('retry').hidden);
});

test('a delayed browser status cannot reinstate the old confirmation code', async () => {
  const {element, notify, stateRequests} = fixture();
  notify();
  stateRequests[1]({preparation: 'workspace'});
  await tick();
  stateRequests[0]({code: 'ABCD-1234', needsConfirmation: true});
  await tick();
  assert.equal(element('title').textContent, '正在启动工作区');
  assert.ok(element('code-area').hidden);
  assert.ok(!element('confirmation').open);
});

test('while waiting for the browser, the confirmation code remains visible', async () => {
  const {element, stateRequests} = fixture();
  stateRequests[0]({code: 'ABCD-0000', needsConfirmation: false});
  await tick();
  assert.equal(element('title').textContent, '等待浏览器确认');
  assert.equal(element('code').textContent, 'ABCD-0000');
  assert.ok(!element('code-area').hidden);
  assert.ok(element('progress').hidden);
  assert.ok(element('reopen').hidden);
});

test('only an approved live browser attempt can be reopened, with the same code and no new login',async()=>{
  let clock,stopped=0;
  const {element,notify,stateRequests,actions}=fixture('waiting',{
    setInterval(fn){clock=fn;return 11;},clearInterval(id){assert.equal(id,11);stopped++;},
  });
  const browser={canReopen:true,expiresAt:Date.now()+90000};
  stateRequests.shift()({code:'ABCD-0042',needsConfirmation:true,browser});
  await tick();
  assert.ok(element('reopen').hidden);
  notify();
  stateRequests.shift()({code:'ABCD-0042',needsConfirmation:false,browser});
  await tick();
  assert.equal(element('reopen').hidden,false);
  assert.match(element('validity').textContent,/剩余 1:/);
  await Promise.all([element('reopen').click(),element('reopen').click()]);
  assert.deepEqual(actions,[['reopen-browser','ABCD-0042']]);
  browser.expiresAt=Date.now()-1;
  clock();
  await element('reopen').click();
  assert.equal(actions.length,1);
  assert.equal(element('code').textContent,'');
  assert.equal(element('reopen').hidden,true);
  assert.match(element('title').textContent,/到期/);
  assert.equal(stopped,1);
});

test('a late browser launch failure cannot overwrite model preparation',async()=>{
  const {element,entry,notify,stateRequests}=fixture('waiting',{setInterval:()=>2,clearInterval(){}},{now:()=>0});
  stateRequests.shift()({code:'ABCD-0000',browser:{canReopen:true,failed:true,expiresAt:Date.now()+120000}});
  await tick();
  assert.match(element('detail').textContent,/默认浏览器/);
  const original=entry.action;
  let reject;
  entry.action=(action,id)=>action==='reopen-browser'?new Promise((_,fail)=>{reject=fail;}):original(action,id);
  const opening=element('reopen').click();
  notify();
  stateRequests.shift()({preparation:'models'});
  await tick();
  reject(Error('synthetic'));
  await opening;
  assert.ok(element('reopen').hidden);
  assert.equal(element('title').textContent,'正在获取可用模型');
  assert.match(element('detail').textContent,/正在加载/);
  assert.equal(element('validity').textContent,'');
});

test('history checks give local advice and explicit retry without starting a new task',async()=>{
  for(const [name,caption,code] of [
   ['history-space','本机空间不足','H1'],['history-schedule','请先核对自动化任务','H2'],
   ['history-access','无法访问本机历史记录','H3'],['history-check','暂时无法载入历史记录','H4']
  ]){
   const {element, actions}=fixture(name);
   assert.equal(element('title').textContent,caption);
   assert.ok(element('detail').textContent.includes(code));
   assert.equal(element('retry').textContent,'重新检查');
   assert.equal(element('retry').hidden,false);
   assert.equal(actions.length,0);
   await element('retry').click();
   assert.equal(actions[0][0],'retry');
  }
});

test('workspace timeout offers a local retry without a fatal dialog', async () => {
  const {element, actions} = fixture('workspace-timeout');
  assert.equal(element('title').textContent, '工作区启动超时');
  assert.equal(element('retry').textContent, '重新启动工作区');
  assert.equal(element('retry').hidden, false);
  await element('retry').click();
  assert.equal(actions[0][0], 'retry');
});

test('workspace startup failure supports retry and reports a local failure',async()=>{
  const {element, actions}=fixture('workspace-failed');
  assert.equal(element('title').textContent,'工作区启动失败');
  assert.match(element('detail').textContent,/自检/);
  assert.equal(element('retry').hidden,false);
  await element('retry').click();
  assert.equal(actions[0][0],'retry');
});

for (const phase of ['expired', 'cancelled', 'unavailable']) {
  test(phase + ' retains the retry action and hides progress', () => {
    const {element, notify, stateRequests} = fixture(phase);
    notify();
    assert.equal(stateRequests.length, 0);
    assert.ok(!element('retry').hidden);
    assert.ok(element('progress').hidden);
  });
}

test('progress refresh clears stale codes, retries the status read only, and resumes normally', async () => {
  const {element, notify, stateRequests, actions} = fixture();
  stateRequests.shift()({code:'ABCD-2345', needsConfirmation:true});
  await tick();
  notify();
  stateRequests.shift()(Promise.reject(Error('state read failed')));
  await tick();
  assert.ok(!element('confirmation').open && element('code-area').hidden);
  assert.equal(element('confirm-code').textContent, '');
  assert.equal(element('retry').textContent, '刷新进度');
  const inflight = element('retry').click();
  const repeated = element('retry').click();
  assert.equal(stateRequests.length, 1);
  stateRequests.shift()({preparation:'workspace',workspaceStage:'workspace-plugins'});
  await Promise.all([inflight, repeated]);
  assert.equal(element('title').textContent, '正在启动工作区');
  assert.deepEqual(actions, []);
});

test('a late status failure cannot clear the current login prompt', async () => {
  const {element, notify, stateRequests} = fixture();
  notify();
  stateRequests[1]({code:'ABCD-1234', needsConfirmation:true});
  await tick();
  stateRequests[0](Promise.reject(Error('old status')));
  await tick();
  assert.equal(element('confirm-code').textContent, 'ABCD-1234');
  assert.equal(element('retry').hidden, true);
});

test('long workspace waits show elapsed seconds without guessed progress or new requests', async () => {
  let ms = 0, timer, stopped = 0;
  const {element, stateRequests, notify, actions} = fixture('waiting', {
    setInterval(fn) { timer = fn; return 17; },
    clearInterval(id) { assert.equal(id, 17); stopped++; },
  }, {now: () => ms});
  stateRequests.shift()({preparation:'models'});
  await tick();
  ms = 4000;
  timer();
  assert.ok(element('duration').hidden);
  notify();
  stateRequests.shift()({preparation:'workspace',workspaceStage:'workspace-plugins'});
  await tick();
  ms = 9000;
  timer();
  assert.equal(element('duration').textContent, '已等待 9 秒');
  assert.equal(stateRequests.length, 0);
  notify();
  stateRequests.shift()({preparation:'models',catalog:{id:2,problem:'empty'}});
  await tick();
  assert.ok(element('duration').hidden);
  assert.equal(stopped, 1);
  assert.deepEqual(actions, []);
});
