import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash, randomUUID} from 'node:crypto';
import {mkdtemp,readFile,rm,stat,chmod,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';

const plugin=new URL('../worker/personal-cloud/native-attachment-plugin.mjs',import.meta.url);
// CI without a bundled runtime substitutes the upstream service definition
// and pathname formatter only. Writes, pins and lifecycle use the real code.
async function load(){
 if(process.env.MAIMI_DSH_RUNTIME_ROOT){
  const req=createRequire(join(process.env.MAIMI_DSH_RUNTIME_ROOT,'package.json'));
  const {Context}=await import(pathToFileURL(req.resolve('@deepseek-ai/cordis')));
  return {Context,...await import(plugin)};
 }
 const script=(await readFile(plugin,'utf8'))
  .replace("'./order-document-receipts.mjs'",JSON.stringify(new URL('order-document-receipts.mjs',plugin).href))
  .replace("'./write-shared-cache.mjs'",JSON.stringify(new URL('write-shared-cache.mjs',plugin).href))
  .replace(/^const require=createRequire.*$/m,'')
  .replace(/^const \{AttachmentStore,AttachmentError\}=.*$/m,
   'class AttachmentStore {constructor(ctx){this.ctx=ctx;}} class AttachmentError extends Error {}')
  .replace(/^const upstream=.*$/m,
   "const upstream={LocalAttachmentStore:class {fileHostPath(ref){const digest=ref.attachmentId.slice(7);return join(this.root,'files',digest.slice(0,2),digest,ref.name);}}};");
 return {Context:class {},...await import('data:text/javascript;base64,'+Buffer.from(script).toString('base64'))};
}
const {Context,ManagedAttachmentStore,withAttachmentScope,CACHE_MARKER}=await load();
const bytes=Buffer.from('synthetic test attachment');
const ref={name:'test.txt',bytes:bytes.length,attachmentId:'sha256:'+createHash('sha256').update(bytes).digest('hex')};
const code={code:'ATTACHMENT_CACHE_LEASE_EXPIRED'};
async function fixture(t,{ttl=86400000}={}){
 const root=await mkdtemp(join(process.env.MAIMI_CACHE_TEST_ROOT||tmpdir(),'lease-'));
 const sid=randomUUID(),owner='b'.repeat(32);
 let clock=Date.parse('2026-12-01T00:00:00Z');
 const now=()=>clock, advance=ms=>{clock+=ms;};
 const meta={status:'active',name:ref.name,expected_bytes:ref.bytes,sha256:ref.attachmentId.slice(7),file_id:randomUUID(),expires_at:new Date(clock+ttl).toISOString()};
 const events=[{type:'user/message',data:{source:{kind:'user'},content:[{type:'file',attachment:ref}]}}];
 const chat={sessions:new Map([[sid,{snapshotEvents:()=>events}]])};
 const calls=[];
 let denied=false;
 const transport=async(op,{sessionId,body})=>{
  assert.equal(sessionId,sid);
  calls.push(op);
  if(denied)throw Object.assign(Error('gone'),{status:410});
  if(op==='resolve'){assert.equal(body.sha256,ref.attachmentId.slice(7));return {...meta};}
  assert.equal(op,'read');
  assert.equal(body.file_id,meta.file_id);
  return {body:[bytes]};
 };
 const stores=[];
 async function create(generation){
  const ctx=new Context();
  const store=new ManagedAttachmentStore(ctx,{tempRoot:root,owner,generation,now,transport});
  stores.push({store,ctx});clearInterval(store.timer);
  await store.ready;
  return store;
 }
 t.after(async()=>{
  try{for(const {store,ctx} of stores){await store.close();await ctx.fiber?.dispose();}}
  finally{await rm(root,{recursive:true,force:true,maxRetries:4});}
 });
 const store=await create(1);
 const copy=(session=sid)=>store.cacheFile(session,ref,meta,[bytes]);
 const path=()=>withAttachmentScope({sessionId:sid},()=>store.fileHostPath(ref));
 const hydrate=()=>withAttachmentScope({sessionId:sid},()=>store.hydrateSession(chat,sid));
 return {store,sid,copy,path,hydrate,advance,now,meta,calls,create,deny:()=>{denied=true;}};
}

async function pausedRead(t,f){
 const {store,sid}=f;
 const controller=new AbortController();
 const stream=store.readFileStream(ref,controller.signal);
 t.after(()=>stream.return());
 const {value}=await withAttachmentScope({sessionId:sid},()=>stream.next());
 assert.deepEqual(value,bytes);
 assert.equal(store.leases.size,1);
 const [item]=store.cache.values();
 return {stream,item,async stop(){
  controller.abort();
  // No next() or return() from the consumer until the pin has gone.
  for(let i=0;i<100&&item.marker.pins!==0&&!item.uncertain;i++)await new Promise(resolve=>setTimeout(resolve,10));
 }};
}

test('cancelled suspended reader permits a new authorized read before iterator disposal',async t=>{
 const f=await fixture(t);
 const {stream,item,stop}=await pausedRead(t,f);
 await stop();
 assert.equal(item.marker.pins,0);
 assert.equal(f.store.leases.size,0);
 const chunks=[];
 await withAttachmentScope({sessionId:f.sid},async()=>{
  for await(const chunk of f.store.readFileStream(ref))chunks.push(chunk);
 });
 assert.deepEqual(Buffer.concat(chunks),bytes);
 assert.deepEqual(f.calls,['resolve','read','resolve','read']);
 await assert.rejects(stream.next(),{name:'AbortError'});
 assert.equal(f.store.leases.size,0);
});

test('stopping a reader cannot confirm a separate remote operation with an unknown outcome',async t=>{
 const f=await fixture(t);
 const {stream,item,stop}=await pausedRead(t,f);
 const job=await f.store.borrowSession(f.sid);
 await job.release({confirmed:false});
 await stop();
 await stream.return();
 assert.equal(f.store.leases.size,1);
 assert.equal(item.marker.pins,1);
 assert.equal(item.marker.uncertain,true);
 await assert.rejects(f.store.borrowSession(f.sid),{code:'ATTACHMENT_CACHE_OUTCOME_UNKNOWN'});
});

test('a revoked attachment stays unavailable after cancelling its paused local reader',async t=>{
 const f=await fixture(t);
 const {stream,item,stop}=await pausedRead(t,f);
 f.deny();
 await f.store.invalidate([f.meta.file_id]);
 await stop();
 await stream.return();
 await f.store.sweep();
 assert.equal(f.store.leases.size,0);
 await assert.rejects(stat(item.path),{code:'ENOENT'});
 await assert.rejects(withAttachmentScope({sessionId:f.sid},()=>f.store.readFileStream(ref).next()),{status:410});
 assert.deepEqual(f.calls,['resolve','read','resolve']);
});

test('idle expiry between timer ticks cannot block fresh workspace RPCs',async t=>{
 const {store,sid,copy,advance}=await fixture(t);
 const file=await copy();
 const other=await copy(randomUUID());
 advance(300000);
 const lease=await store.borrowSession(sid);
 assert.equal(lease.pinnedFileBytes(file.path),undefined);
 await assert.rejects(stat(file.path),{code:'ENOENT'});
 assert.ok((await stat(other.path)).isFile());
 assert.equal(store.cacheBytes,bytes.length);
 assert.equal(await lease.release({confirmed:false}),false);
 assert.equal(store.leases.size,0);
});

test('fresh copies in the same session remain pinned when an idle entry expires',async t=>{
 const {store,sid,copy,advance,meta}=await fixture(t);
 const old=await copy();
 advance(200000);
 const live=await store.cacheFile(sid,{...ref,name:'second.txt'},{...meta,file_id:randomUUID()},[bytes]);
 advance(100001);
 const lease=await store.borrowSession(sid);
 assert.equal(lease.pinnedFileBytes(old.path),undefined);
 assert.equal(lease.pinnedFileBytes(live.path),bytes.length);
 assert.equal(live.marker.pins,1);
 await lease.release({confirmed:true});
 assert.equal(live.marker.pins,0);
});

test('new prompt refreshes an idle near-expiry copy only after authorization',async t=>{
 const {hydrate,calls,path,advance,store,now}=await fixture(t);
 await hydrate();const first=path();
 advance(60000);await hydrate();
 assert.equal(path(),first);
 assert.deepEqual(calls,['resolve','read','resolve']);
 advance(239999);await hydrate();
 const next=path();
 assert.ok(next);assert.notEqual(next,first);
 assert.deepEqual(calls,['resolve','read','resolve','resolve','read']);
 await assert.rejects(stat(first),{code:'ENOENT'});
 const [item]=store.cache.values();
 assert.equal(item.expires,now()+300000);
 advance(2);
 assert.equal(path(),next);
 assert.equal(store.cacheBytes,bytes.length);
});

test('source deadline is never renewed by an idle cache refresh',async t=>{
 const {hydrate,calls,path,advance,store,sid,deny,meta}=await fixture(t,{ttl:300000});
 await hydrate();advance(299999);await hydrate();
 assert.deepEqual(calls,['resolve','read','resolve']);
 const [item]=store.cache.values();
 assert.equal(item.expires,Date.parse(meta.expires_at));
 advance(1);deny();await hydrate();
 assert.equal(path(),undefined);
 const lease=await store.borrowSession(sid);
 assert.equal(lease.pinnedFileBytes(item.path),undefined);
 await lease.release({confirmed:true});
 assert.equal(store.cacheBytes,0);
});

test('previous generation with unresolved pins remains fenced even after TTL',async t=>{
 const {store,copy,sid,create,advance}=await fixture(t);
 const item=await copy();const lease=await store.borrowSession(sid);
 await lease.release({confirmed:false});
 await store.close();
 const restored=await create(2);
 advance(400000);
 assert.equal(restored.cacheBlocked,false);
 await assert.rejects(restored.borrowSession(sid),code);
 const marker=JSON.parse(await readFile(join(item.root,CACHE_MARKER)));
 assert.equal(marker.pins,1);assert.equal(marker.uncertain,true);
 assert.equal(restored.cacheBytes,bytes.length);
});

test('expired active pin remains fenced until explicit successful completion',async t=>{
 const {store,sid,copy,advance,hydrate,calls,deny}=await fixture(t);
 const item=await copy();
 const first=await store.borrowSession(sid);
 advance(299999);await hydrate();
 assert.deepEqual(calls,['resolve']);
 advance(1);deny();
 await assert.rejects(store.borrowSession(sid),code);
 assert.equal(item.marker.pins,1);
 assert.ok((await stat(item.path)).isFile());
 await first.release({confirmed:true});
 await hydrate();
 const lease=await store.borrowSession(sid);
 assert.equal(lease.pinnedFileBytes(item.path),undefined);
 await lease.release({confirmed:true});
});

test('unknown execution never reopens on expiry, revocation or elapsed time',async t=>{
 const {store,sid,copy,advance,meta}=await fixture(t);
 const item=await copy();
 const job=await store.borrowSession(sid);
 await job.release({confirmed:false});
 await job.release({confirmed:true});
 advance(90000000);await store.invalidate([meta.file_id]);
 await assert.rejects(store.borrowSession(sid),{code:'ATTACHMENT_CACHE_OUTCOME_UNKNOWN'});
 await assert.rejects(copy());
 assert.equal(item.marker.uncertain,true);
 assert.ok((await stat(item.path)).isFile());
 const other=await store.borrowSession(randomUUID());
 await other.release({confirmed:true});
});

test('revoke while active denies reuse until all holders confirm',async t=>{
 const {store,sid,copy,path,meta}=await fixture(t);
 await copy();
 const one=await store.borrowSession(sid),two=await store.borrowSession(sid);
 await store.invalidate([meta.file_id]);
 assert.equal(path(),undefined);
 await assert.rejects(store.borrowSession(sid),code);
 await one.release({confirmed:true});
 await assert.rejects(store.borrowSession(sid),code);
 await two.release({confirmed:true});
 assert.equal(store.cacheBytes,0);
 const next=await store.borrowSession(sid);await next.release({confirmed:true});
});


test('a long running job crosses five minutes, new helpers renew its exact authorized copy',async t=>{
 const {store,sid,copy,advance,path,calls,now,meta}=await fixture(t);
 const old=await copy();
 const job=await store.borrowSession(sid);
 const issued=now();
 advance(300001);
 await store.sweep();
 assert.equal(path(),undefined);
 for(const rpc of ['pwd','ls','read_image']){
  const next=await store.borrowSession(sid);
  assert.equal(next.pinnedFileBytes(old.path),bytes.length,rpc);
  assert.equal(path(),old.path);
  assert.equal(old.marker.pins,2);
  await next.release({confirmed:true});
  advance(25000);
 }
 assert.deepEqual(calls,['resolve']);
 const marker=JSON.parse(await readFile(join(old.root,CACHE_MARKER)));
 assert.equal(marker.pins,1);
 assert.equal(Date.parse(marker.created_at),issued+300001);
 assert.equal(Date.parse(marker.expires_at),issued+600001);
 assert.equal(marker.source_expires_at,meta.expires_at);
 assert.equal(marker.uncertain,false);
 assert.equal(store.cacheBytes,bytes.length);
 await job.release({confirmed:true});
 assert.equal(old.marker.pins,0);
 advance(225000);
 await store.sweep();
 assert.equal(store.cacheBytes,0);
});

test('source TTL caps active renewal and holds the final pin until confirmed',async t=>{
 const {store,sid,copy,advance,meta,calls}=await fixture(t,{ttl:310000});
 const old=await copy(),job=await store.borrowSession(sid);
 advance(300001);
 const helper=await store.borrowSession(sid);
 assert.equal(old.expires,Date.parse(meta.expires_at));
 await helper.release({confirmed:true});
 advance(9999);
 await assert.rejects(store.borrowSession(sid),code);
 assert.deepEqual(calls,['resolve']);
 assert.equal(old.marker.pins,1);
 await job.release({confirmed:true});
 assert.equal(store.cacheBytes,0);
});

test('changed authorization, identity or digest can never refresh an occupied entry',async t=>{
 const {store,sid,copy,advance,meta}=await fixture(t);
 const old=await copy(),job=await store.borrowSession(sid);
 advance(300001);
 const deadline=old.expires;
 for(const [key,value] of Object.entries({status:'expired',file_id:randomUUID(),name:'other.txt',
     expected_bytes:999,sha256:'f'.repeat(64),expires_at:'invalid'})){
  const prior=meta[key];
  meta[key]=value;
  await assert.rejects(store.borrowSession(sid),code);
  assert.equal(old.expires,deadline);
  assert.equal(old.marker.pins,1);
  meta[key]=prior;
 }
 await job.release({confirmed:true});
});

test('active lease expiry during revocation cannot race a grant back into service',async t=>{
 const {store,sid,copy,advance,meta}=await fixture(t);
 const item=await copy(),job=await store.borrowSession(sid);
 advance(300001);
 const {promise,resolve}=Promise.withResolvers();
 const notified=Promise.withResolvers();
 store.transport=async()=>{notified.resolve();await promise;return {...meta};};
 const pending=store.borrowSession(sid);
 const rejected=assert.rejects(pending,code);
 await Promise.race([notified.promise,rejected.then(()=>{throw Error('authorization was not checked');})]);
 await store.invalidate([meta.file_id]);
 resolve();
 await rejected;
 assert.equal(item.marker.pins,1);
 await job.release({confirmed:true});
 assert.equal(store.cacheBytes,0);
});

test('authorized reuse from a later prompt keeps the same pinned path',async t=>{
 const {store,sid,copy,hydrate,advance,path,calls}=await fixture(t);
 const item=await copy(),job=await store.borrowSession(sid);
 advance(301000);
 await store.sweep();
 await hydrate();
 assert.equal(path(),item.path);
 assert.deepEqual(calls,['resolve']);
 await job.release({confirmed:true});
});

test('concurrent helpers preserve the background pin through confirmed completion',async t=>{
 const {store,sid,copy,advance,path}=await fixture(t);
 const item=await copy();
 const first=await store.borrowSession(sid);
 advance(300001);await store.sweep();
 const helpers=await Promise.all(Array.from({length:6},()=>store.borrowSession(sid)));
 assert.equal(item.marker.pins,7);
 await Promise.all(helpers.map(l=>l.release({confirmed:true})));
 assert.equal(item.marker.pins,1);
 assert.equal(path(),item.path);
 await first.release({confirmed:true});
 assert.equal(item.marker.pins,0);
 assert.equal(store.leases.size,0);
});

test('same-size changed bytes from the same path fail the local integrity check',async t=>{
 const {store,sid,copy,advance}=await fixture(t);
 const item=await copy(),first=await store.borrowSession(sid);
 const oldExpiry=item.expires;
 advance(300001);
 await chmod(item.path,0o600);
 await writeFile(item.path,Buffer.alloc(item.bytes));
 await assert.rejects(store.borrowSession(sid),code);
 assert.equal(item.expires,oldExpiry);
 assert.equal(item.marker.pins,1);
 await first.release({confirmed:true});
});

test('losing the background result during the recheck preserves the unknown fence',async t=>{
 const {store,sid,copy,advance,meta}=await fixture(t);
 const item=await copy(),job=await store.borrowSession(sid);
 const expiry=item.expires;
 advance(300001);
 const answer=Promise.withResolvers(),seen=Promise.withResolvers();
 store.transport=async()=>{seen.resolve();await answer.promise;return {...meta};};
 const pending=assert.rejects(store.borrowSession(sid),{code:'ATTACHMENT_CACHE_OUTCOME_UNKNOWN'});
 await Promise.race([seen.promise,pending.then(()=>{throw Error('expected recheck');})]);
 await job.release({confirmed:false});
 answer.resolve();
 await pending;
 assert.equal(item.expires,expiry);
 assert.equal(item.marker.pins,1);
 assert.equal(item.marker.uncertain,true);
});
