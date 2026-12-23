import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {openDesktopOutcomes} from '../shell/maimi/desktop-outcomes.mjs';
import {startDesktopTelemetry} from '../shell/maimi/desktop-telemetry.mjs';

function fixture(t) {
  const dir=mkdtempSync(join(tmpdir(),'desktop-outcome-test-'));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  return dir;
}

test('persist only whitelisted categories, drop injected fields and expire offline events', t=>{
  const dir=fixture(t);
  let current=2_000_000_000_000;
  const open=()=>openDesktopOutcomes(dir,'0.15.15',{clock:()=>current});
  const queue=open();
  queue.fatal('host',new Error('ECONNRESET /sensitive/example?access_token=secret'));
  const e=queue.peek();
  assert.deepEqual(Object.keys(e).sort(),['at','id','kind','reason','version']);
  assert.equal(e.kind,'runtime_host');
  assert.equal(e.reason,'network');
  const file=join(dir,'desktop-outcomes-v1.json');
  assert.doesNotMatch(readFileSync(file,'utf8'),/sensitive|secret|ECONNRESET/);
  const stored=JSON.parse(readFileSync(file,'utf8'));
  stored.events.unshift({...e,comment:'do not send'});
  writeFileSync(file,JSON.stringify(stored));
  assert.deepEqual(open().peek(),e);
  for(let i=0;i<40;i++)queue.updateError({failedOperation:'download',downloadFailure:'space'});
  assert.equal(JSON.parse(readFileSync(file,'utf8')).events.length,32);
  assert.deepEqual(readdirSync(dir),['desktop-outcomes-v1.json']);
  current+=8*86400*1000;
  assert.equal(open().peek(),undefined);
});

test('installation success requires a confirmed handoff and a launch at that version', t=>{
  const dir=fixture(t);
  const open=v=>openDesktopOutcomes(dir,v);
  open('1.0.0').armInstall('1.1.0');
  assert.equal(open('1.0.0').peek(),undefined);
  let event=open('1.1.0').peek();
  assert.equal(event.kind,'installed');
  assert.equal(event.reason,'none');
  assert.equal(event.version,'1.1.0');
  const next=open('1.1.0');
  assert.equal(next.peek().id,event.id);
  next.acknowledge(event.id);
  next.armInstall('1.2.0');
  next.updateError({failedOperation:'install',message:'HASH MISMATCH'});
  const after=open('1.2.0');
  event=after.peek();
  assert.equal(event.kind,'update_install');
  assert.equal(event.reason,'integrity');
  after.acknowledge(event.id);
  assert.equal(after.peek(),undefined);
  assert.equal(open('1.2.1').peek(),undefined);
  assert.equal(open('1.2.3-unverified'),undefined);
});

test('reopening the old release warns once without reporting a false failure or losing a later successful launch',t=>{
  const dir=fixture(t), open=(v='1.0.0')=>openDesktopOutcomes(dir,v);
  const first=open();
  first.armInstall('1.1.0');
  assert.equal(first.pendingTarget(),undefined);
  const old=open();
  assert.equal(old.pendingTarget(),'1.1.0');
  assert.equal(old.pendingTarget(),undefined);
  assert.equal(open().pendingTarget(),undefined);
  assert.equal(open().peek(),undefined);
  const updated=open('1.1.0');
  assert.equal(updated.pendingTarget(),undefined);
  assert.equal(updated.peek().kind,'installed');
  updated.armInstall('1.2.0');
  assert.equal(open('1.3.0').pendingTarget(),undefined);
  assert.equal(open('1.1.0').pendingTarget(),undefined);
  open().armInstall('1.5.0');
  open().updateError({failedOperation:'install'});
  assert.equal(open().pendingTarget(),undefined);
});

test('transient failure retains event; rejected outcome does not block the heartbeat or the next event',async t=>{
  const queue=openDesktopOutcomes(fixture(t),'1.1.0');
  queue.fatal('renderer',new Error('example'));
  const id=queue.peek().id, requests=[];
  let tick;
  const responses=[
    {status:503},Object.assign(Error('schema rejected'),{status:422}),{status:200,value:{status:'recorded'}},
    {status:200,value:{status:'recorded',outcome_id:id}},{status:200,value:{status:'recorded'}}
  ];
  const client=startDesktopTelemetry({
    version:queue.version, outcomes:queue, getAuthorization:()=>({token:'sample',expiresAt:Date.now()+86400e3}),
    setTimer:(fn,delay)=>{if(delay!==5000)tick=fn;return{};},clearTimer:()=>{},
    request:async(_url,{body})=>{requests.push(body);const reply=responses.shift();if(reply instanceof Error)throw reply;return reply;}
  });
  try {
    await tick();
    assert.equal(queue.peek().id,id);
    await tick();await tick();await tick();
    assert.equal(queue.peek(),undefined);
    assert.deepEqual(requests.map(r=>r.outcome?.id??null),[id,id,null,null,null]);
    assert.deepEqual(requests.at(-1),{version:'1.1.0'});
  } finally { client.stop(); }
});
