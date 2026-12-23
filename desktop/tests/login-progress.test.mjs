import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {setImmediate as tick} from 'node:timers/promises';
import {test} from 'node:test';
import {runInNewContext} from 'node:vm';

const source = readFileSync(new URL('../shell/renderer/company-login.js', import.meta.url), 'utf8');

function fixture(phase = 'waiting') {
  const elements = new Map();
  function element(id) {
    if (!elements.has(id)) {
      elements.set(id, {
        hidden: ['retry', 'switch-account', 'progress', 'code-area'].includes(id),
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
    window: {maimiEntry: entry}, document: {getElementById: element}, URL,
    location: {href: 'dsh-app://shell/company-login.html?state=' + phase},
  });
  return {element, notify, stateRequests, actions};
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
