import assert from 'node:assert/strict';
import {test} from 'node:test';
import {createRequire} from 'node:module';
import {join, resolve} from 'node:path';
import {setImmediate as tick} from 'node:timers/promises';

const root = process.env.MAIMI_TEST_INSTALLED_APP
  ? resolve(process.env.MAIMI_TEST_INSTALLED_APP) : resolve(import.meta.dirname, '../shell');
const api = createRequire(import.meta.url)(join(root, 'maimi/company-auth/auth.cjs'));

function fixture(t, pending) {
  t.mock.timers.enable({apis:['setTimeout']});
  let calls = 0, wake, detached = 0;
  const controller = new AbortController();
  t.mock.method(globalThis, 'fetch', async url => {
    const path = new URL(url).pathname;
    if (path === '/v1/desktop/auth/start') return Response.json({
      browser_url: api.GATEWAY + '/v1/desktop/auth/authorize', flow_id: 'test',
      expires_in: 60, verification_code: 'ABCD-1234',
    });
    assert.equal(path,'/v1/desktop/auth/exchange');
    if (++calls <= pending) return Response.json({status:'pending'}, {status:202});
    return Response.json({token_type:'bearer',access_token:'fixture',expires_in:300,user:{user_no:'sample'}});
  });
  const started = api.signIn(async () => cb => {
    assert.equal(wake,undefined);
    wake = cb;
    return () => { wake = undefined; ++detached; };
  }, {signal:controller.signal});
  return {started,controller,get wake(){return wake;},get calls(){return calls;},get detached(){return detached;}};
}

test('return from browser advances at most one pending poll and still needs server approval', async t => {
  const f = fixture(t,2);
  await tick();
  const wake = f.wake;
  wake(); wake();
  assert.equal(f.calls,1);
  t.mock.timers.tick(205);
  await tick();
  assert.equal(f.calls,2);
  assert.equal(f.detached,1);
  assert.equal(f.wake,undefined);
  wake();
  t.mock.timers.tick(999);
  await tick();
  assert.equal(f.calls,2);
  t.mock.timers.tick(1);
  assert.equal((await f.started).user.user_no,'sample');
  assert.equal(f.calls,3);
});

test('browser in background retains normal cadence and detaches the listener', async t => {
  const f = fixture(t,1);
  await tick();
  t.mock.timers.tick(999);
  assert.equal(f.calls,1);
  t.mock.timers.tick(1);
  await f.started;
  assert.equal(f.detached,1);
  assert.equal(f.calls,2);
});

test('closing during the accelerated delay never resumes polling', async t => {
  const f = fixture(t,2);
  await tick();
  const wake = f.wake;
  wake();
  f.controller.abort();
  await assert.rejects(f.started,{name:'AbortError'});
  wake();
  t.mock.timers.tick(2000);
  assert.equal(f.calls,1);
  assert.equal(f.detached,1);
});

test('immediate exchange never attaches a focus listener', async t => {
  const f = fixture(t,0);
  await f.started;
  assert.equal(f.calls,1);
  assert.equal(f.wake,undefined);
  assert.equal(f.detached,0);
});
