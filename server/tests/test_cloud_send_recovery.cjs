const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const filename = path.join(__dirname, '../gateway/app/cloud_session.js');
const source = fs.readFileSync(filename, 'utf8').split('(function installWebSession(){')[0];

function scheduledRecovery(open) {
  const context = {AbortController, Event};
  vm.runInNewContext(source, context);
  const timers = new Map(), probes = [];
  let id=0, foreground=true;
  const recovery=context.__MEGMEET_CREATE_CLOUD_RECOVERY__({
    setTimeout(fn,ms){timers.set(++id,{ms,fn});return id;}, clearTimeout(id){timers.delete(id);},
    foreground:()=>foreground, openURL:'/open',presenceURL:'/presence',
    request:async (url,init)=>{
      if(url==='/open')return open(JSON.parse(init.body));
      if(url==='/presence')probes.push([JSON.parse(init.body),init.headers['X-Maimi-Presence']]);
      return Response.json({});
    },
  });
  recovery.attachNative({getState:()=> 'connected',getGeneration:()=>1,subscribe:()=>()=>{},reconnect(){}});
  return {recovery,probes,
    visible(value){foreground=value;recovery.visibility(value);},
    count(ms){return [...timers.values()].filter(t=>t.ms===ms).length;},
    async run(ms){
      const item=[...timers].find(([,t])=>t.ms===ms);
      assert.ok(item,'missing timer '+ms);timers.delete(item[0]);item[1].fn();
      await new Promise(resolve=>setImmediate(resolve));
    },
  };
}
const ticket='10000000-0000-0000-0000-000000000000';
const queued = () => Response.json({status:'queued',position:1,request_id:ticket,expires_at:Date.now()/1000+180},{status:202});

test('a suspended poll wakes with the same queue ticket and never resends a cancelled send', async () => {
  const opens=[];
  const ctl=scheduledRecovery(body=>{opens.push(body);return opens.length===1?queued():Response.json({});});
  const {recovery}=ctl;
  try{
    recovery.start();
    recovery.released(true);
    await new Promise(resolve=>setImmediate(resolve));
    assert.equal(recovery.getSnapshot().status,'queued');
    const send=recovery.beforeSend();
    ctl.visible(false);
    assert.equal(await send,false);
    await ctl.run(5000);
    assert.equal(recovery.readyForTyping(),false);
    ctl.visible(true);
    await new Promise(resolve=>setImmediate(resolve));
    assert.deepEqual(opens,[{},{queue_request_id:ticket}]);
    assert.equal(recovery.readyForTyping(),true);
    assert.equal(ctl.count(30000),2); // reconnect deadline and the periodic presence
  }finally{recovery.dispose();}
});

test('cancelling the queue preserves the heartbeat and a new explicit attempt can rejoin',async()=>{
  let n=0;
  const ctl=scheduledRecovery(()=>++n===1?queued():Response.json({}));
  const {recovery}=ctl;
  try{
    recovery.start();
    const waiting=recovery.recover('manual');
    await new Promise(resolve=>setImmediate(resolve));
    await recovery.cancelQueue();
    assert.equal(recovery.getSnapshot().status,'queue_cancelled');
    assert.equal(ctl.count(30000),1);
    await ctl.run(5000);
    assert.equal(await waiting,false);
    assert.equal(await recovery.beforeSend(),true);
    await ctl.run(30000);
    assert.equal(ctl.probes.at(-1)[1],'activity-status');
    assert.equal(ctl.count(30000),1);
  }finally{recovery.dispose();}
});

test('a successful manual recovery supersedes the previous failure retry',async()=>{
  let n=0;
  const ctl=scheduledRecovery(()=>Response.json({},{status:++n===1?503:200}));
  const {recovery}=ctl;
  try{
    assert.equal(await recovery.recover('manual'),false);
    assert.equal(ctl.count(5000),1);
    assert.equal(await recovery.recover('manual'),true);
    assert.equal(recovery.readyForTyping(),true);
    assert.equal(ctl.count(5000),0);
    assert.equal(n,2);
  }finally{recovery.dispose();}
});

test('aborting one caller does not consume another caller’s send or duplicate a shared probe',async()=>{
  const context={AbortController,Event};
  vm.runInNewContext(source,context);
  let complete, probes=0;
  const recovery=context.__MEGMEET_CREATE_CLOUD_RECOVERY__({
    setTimeout:()=>1,clearTimeout(){},presenceURL:'/presence',
    request:()=>{probes++;return new Promise(resolve=>{complete=resolve;});},
  });
  recovery.attachNative({getState:()=> 'connected',getGeneration:()=>1,subscribe:()=>()=>{}});
  try{
    const ctrl=new AbortController();
    const first=recovery.beforeSend(ctrl.signal),second=recovery.beforeSend();
    ctrl.abort();
    assert.equal(await first,false);
    complete(Response.json({}));
    assert.equal(await second,true);
    assert.equal(probes,1);
  }finally{recovery.dispose();}
});

test('DSH relative fetch uses the chat document base for sending and recovery', async () => {
  const events = [], sent = [], checks = [];
  let status = 503, nativeStatus = 200;
  const context = {
    AbortController, Event, URL, Response, crypto, navigator:{onLine:true},
    location:new URL('https://example.invalid/maimi/web/chat'),
    document:{baseURI:'https://example.invalid/',readyState:'loading',hidden:false,addEventListener(){}},
    setTimeout, clearTimeout, addEventListener(){}, dispatchEvent:event=>events.push(event.type),
    fetch:async (url, init) => {
      if (url === '/v1/personal-cloud/presence') {
        checks.push(init.headers['X-Maimi-Presence']);
        return Response.json({}, {status});
      }
      sent.push(url);
      return Response.json({detail:'personal_cloud_open_required'}, {status:nativeStatus});
    }
  };
  context.window = context;
  vm.runInNewContext(fs.readFileSync(filename, 'utf8'), context);
  const recovery = context.__MEGMEET_CLOUD_RECOVERY__;
  recovery.attachNative({getState: () => 'connected', subscribe: () => () => {}});
  const post = {method:'POST'};
  try {
    for (const input of ['api/session/create','api/session/prompt','/api/session/prompt',
        new Request('https://example.invalid/api/session/prompt',post)]) {
      await assert.rejects(context.fetch(input,post));
    }
    assert.deepEqual(sent,[]);
    assert.deepEqual(checks,Array(4).fill('before-send'));
    await context.fetch('https://elsewhere.invalid/api/session/prompt',post);
    assert.equal(checks.length,4);
    status=200;
    await context.fetch('api/session/prompt',post);
    assert.deepEqual(sent,['https://elsewhere.invalid/api/session/prompt','api/session/prompt']);
    assert.equal(checks.length,5);
    nativeStatus=401;
    await context.fetch('api/session/list');
    assert.deepEqual(events,['maimi:verify-web-session']);
    assert.equal(recovery.getSnapshot().status,'ready');
    nativeStatus=409;
    await context.fetch('api/session/list');
    assert.equal(recovery.getSnapshot().status,'idle_released');
    assert.equal(sent.length,4);
  } finally { recovery.dispose(); }
});

test('a rejected recovery is retryable while IAM verification remains independent', async () => {
  const events = [];
  const context = {AbortController, Event, dispatchEvent: event=>events.push(event.type)};
  vm.runInNewContext(source, context);
  let status = 401;
  const recovery = context.__MEGMEET_CREATE_CLOUD_RECOVERY__({
    setTimeout: () => 1, clearTimeout() {}, foreground: () => true,
    openURL:'/open', presenceURL:'/presence', request: async () => Response.json({}, {status}),
  });
  recovery.attachNative({getState: () => 'connected', subscribe: () => () => {}});
  try {
    assert.equal(await recovery.recover('manual'), false);
    assert.equal(recovery.getSnapshot().status,'recovery_failed');
    assert.equal(await recovery.recover('online'), false);
    assert.equal(recovery.getSnapshot().status,'recovery_failed');
    assert.deepEqual(events,['maimi:verify-web-session','maimi:verify-web-session']);
    status = 200;
    assert.equal(await recovery.recover('manual'), true);
    assert.equal(recovery.getSnapshot().status,'ready');
    recovery.auth(401,true);
    assert.equal(recovery.getSnapshot().status,'expired');
    assert.equal(await recovery.beforeSend(),false);
  } finally { recovery.dispose(); }
});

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
