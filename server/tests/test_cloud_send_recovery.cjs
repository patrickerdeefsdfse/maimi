const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const filename = path.join(__dirname, '../gateway/app/cloud_session.js');
const source = fs.readFileSync(filename, 'utf8').split('(function installWebSession(){')[0];

test('foreground sends share only a live lease probe and still handle rejection', async () => {
  const context = { AbortController, Event };
  vm.runInNewContext(source, context);
  const flags = [];
  let status = 200;
  const recovery = context.__MEGMEET_CREATE_CLOUD_RECOVERY__({
    setTimeout: () => 1, clearTimeout() {}, foreground: () => true, presenceURL: '/presence',
    async request(url, init) {
      assert.equal(url, '/presence');
      flags.push(init.headers['X-Maimi-Presence']);
      return Response.json({}, {status});
    },
  });
  recovery.attachNative({getState: () => 'connected', subscribe: () => () => {}});
  try {
    assert.deepEqual(await Promise.all([recovery.beforeSend(),recovery.beforeSend()]),[true,true]);
    assert.deepEqual(flags,['before-send']);
    recovery.visibility();
    assert.deepEqual(flags,['before-send',undefined]);
    status = 403;
    assert.equal(await recovery.beforeSend(), false);
    assert.equal(recovery.getSnapshot().status, 'blocked');
  } finally {
    recovery.dispose();
  }
});

test('concurrent sends share one recovery after reload with an exhausted retry budget', async () => {
  const context = { AbortController, Event };
  vm.runInNewContext(source, context);
  let saved = JSON.stringify({ started: 100, attempts: 3, refreshes: 0 });
  let openRequests = 0;
  let timerId = 0;
  const recovery = context.__MEGMEET_CREATE_CLOUD_RECOVERY__({
    now: () => 101,
    setTimeout: () => ++timerId,
    clearTimeout() {},
    foreground: () => true,
    storage: { getItem: () => saved, setItem: (_, value) => { saved = value; } },
    presenceURL: '/presence',
    openURL: '/open',
    async request(url) {
      if (url === '/presence') {
        if (openRequests) return Response.json({ busy: false });
        return Response.json({ detail: 'personal_cloud_open_required' }, { status: 409 });
      }
      assert.equal(url, '/open');
      openRequests++;
      return Response.json({});
    },
  });
  recovery.attachNative({
    getState: () => 'connected', getGeneration: () => 1,
    subscribe: () => () => {}, reconnect() {},
  });
  try {
    assert.deepEqual(await Promise.all([recovery.beforeSend(), recovery.beforeSend()]), [true, true]);
    assert.equal(await recovery.beforeSend(), true);
    assert.equal(openRequests, 1);
  } finally {
    recovery.dispose();
  }
});
