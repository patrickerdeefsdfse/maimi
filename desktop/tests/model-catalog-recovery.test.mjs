import assert from 'node:assert/strict';
import {mkdtempSync, realpathSync, rmSync} from 'node:fs';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {dirname, join, resolve} from 'node:path';
import {test} from 'node:test';
import {pathToFileURL} from 'node:url';

const root = process.env.MAIMI_TEST_INSTALLED_APP ?? resolve(import.meta.dirname, '../shell');
const {signInAndStartCompanyNativeSession} = await import(pathToFileURL(join(root, 'maimi/company-desktop-session.mjs')));
const api = createRequire(import.meta.url)(join(root, 'maimi/company-auth/auth.cjs'));
const ok = {data: [{id: 'test-flash'}], default_model: 'test-flash'};
const empty = {data: [], default_model: null};
const untilProfile = Error('end isolated test before opening the local host');

function fixture(t, results, decide = () => 'retry-models') {
  const parent = realpathSync(tmpdir());
  const dir = mkdtempSync(join(parent, 'maimi-model-test-'));
  t.after(() => {
    assert.equal(dirname(realpathSync(dir)), parent);
    assert.equal(realpathSync(dir), dir);
    rmSync(dir, {force: true, recursive: true});
  });
  const controller = new AbortController();
  const calls = [];
  let logins = 0;
  t.mock.method(globalThis, 'fetch', async () => { throw Error('network forbidden'); });
  t.mock.method(api, 'signIn', async () => {
    calls.push('login');
    logins++;
    return {user:{user_no:'M0000000' + logins}, token:'fixture-' + logins, expiresAt:Date.now() + 60_000};
  });
  t.mock.method(api, 'signOut', async () => { calls.push('sign-out'); });
  t.mock.method(api, 'jsonRequest', async (endpoint, {token}) => {
    calls.push('list-' + token);
    if (endpoint !== '/v1/personal-model/models' || !results.length) throw Error('unexpected catalog request');
    const value = results.shift();
    if (typeof value === 'number') throw Object.assign(Error('simulated failure'), {status: value});
    return {status: 200, value};
  });
  const request = () => signInAndStartCompanyNativeSession({
    stateRoot: join(dir, 'state'), signal: controller.signal,
    safeStorage: {isEncryptionAvailable: () => false},
    openBrowser: async () => { throw Error('browser forbidden'); },
    onCatalogProblem: async (problem, expiresAt) => {
      calls.push(problem);
      if (calls.length > 20 || !(expiresAt > Date.now())) return 'cancelled';
      return decide(controller, problem);
    },
    onProfileReady() {
      calls.push('profile');
      throw untilProfile;
    },
  });
  return {calls, request};
}

for (const [value, problem] of [
  [empty, 'empty'], [403, 'denied'], [503, 'unavailable'], [429, 'unavailable'],
  [undefined, 'unavailable'], [{data:[{id: null}]}, 'unavailable'], [{data:[{}]}, 'unavailable'],
  [{data:'invalid'}, 'unavailable'], [{data:[{id:'invalid id'}]}, 'unavailable'],
]) {
  test('recovers without a second login after ' + JSON.stringify(value), async t => {
    const {calls, request} = fixture(t, [value, ok]);
    await assert.rejects(request, error => error === untilProfile);
    assert.deepEqual(calls, ['login', 'list-fixture-1', problem, 'list-fixture-1', 'profile']);
  });
}

test('switching accounts signs out before obtaining the next identity and grants', async t => {
  const {calls, request} = fixture(t, [empty, ok], () => 'switch-account');
  await assert.rejects(request, error => error === untilProfile);
  assert.deepEqual(calls, ['login', 'list-fixture-1', 'empty', 'sign-out', 'login', 'list-fixture-2', 'profile']);
});

test('a rejected session returns directly to the login view', async t => {
  const {calls, request} = fixture(t, [401]);
  await assert.rejects(request, {name:'CompanySignInError', message:'expired'});
  assert.deepEqual(calls, ['login', 'list-fixture-1']);
});

test('an expired model prompt cannot start a workspace', async t => {
  const {calls, request} = fixture(t, [empty], () => 'expired');
  await assert.rejects(request, {name:'CompanySignInError', message:'expired'});
  assert.deepEqual(calls, ['login', 'list-fixture-1', 'empty']);
});

test('shutdown cancels a retry before another model request', async t => {
  const {calls, request} = fixture(t, [empty], controller => {
    controller.abort();
    return 'retry-models';
  });
  await assert.rejects(request, {name:'CompanySignInError', message:'cancelled'});
  assert.deepEqual(calls, ['login', 'list-fixture-1', 'empty']);
});
