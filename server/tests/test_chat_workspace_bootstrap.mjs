import {test} from 'node:test';
import assert from 'node:assert/strict';
import {openPrivateWorkspace} from '../worker/personal-cloud/startup-listener.mjs';
import {managedProviderReadiness} from '../worker/personal-cloud/provider-readiness.mjs';

const valid=managedProviderReadiness({pgReadVerified:true});
const ok=()=>Response.json(valid);
const create=async()=>({workspace:{workspaceId:'example',title:'云端工作区'}});
const start=(request,rpc=create,phase=()=>{})=>openPrivateWorkspace({
  base:'http://worker.invalid',cookie:'synthetic',request,rpc,phase,
});

test('probe and workspace start independently, but neither can publish without the other',async()=>{
  const workspace=Promise.withResolvers(),providers=Promise.withResolvers();
  const phases=[],calls=[];
  let done=false;
  const task=start(async(url,options)=>{
    calls.push('read');
    assert.equal(url,'http://worker.invalid/api/megmeet-cloud/provider-readiness');
    assert.deepEqual(options.headers,{Cookie:'synthetic'});
    assert.equal(options.redirect,'error');
    return providers.promise;
  },async(method,body)=>{
    calls.push(method);
    assert.deepEqual(body,{path:'/workspace'});
    return workspace.promise;
  },stage=>phases.push(stage)).then(id=>{done=true;return id;});
  await new Promise(setImmediate);
  assert.deepEqual(calls.sort(),['read','workspace/create']);
  workspace.resolve(await create());
  await new Promise(setImmediate);
  assert.equal(done,false);
  assert.deepEqual(phases,['WORKSPACE_CREATE','PERSISTENCE_PROVIDERS']);
  providers.resolve(ok());
  assert.equal(await task,'example');
});

test('a successful probe cannot skip rename or expose another workspace',async()=>{
  const renamed=Promise.withResolvers(),calls=[];
  let done=false;
  const pending=start(ok,async(method,body)=>{
    calls.push(method);
    if(method==='workspace/create')return {workspace:{workspaceId:'first',title:'initial'}};
    assert.deepEqual(body,{workspaceId:'first',title:'云端工作区'});
    return renamed.promise;
  }).then(id=>{done=true;return id;});
  await new Promise(setImmediate);
  assert.deepEqual(calls,['workspace/create','workspace/rename']);
  assert.equal(done,false);
  assert.equal(await openPrivateWorkspace({base:'http://second.invalid',cookie:'other',phase:()=>{},
    rpc:async()=>({workspace:{workspaceId:'second',title:'云端工作区'}}),
    request:async(url,options)=>{
      assert.equal(url,'http://second.invalid/api/megmeet-cloud/provider-readiness');
      assert.equal(options.headers.Cookie,'other');
      return ok();
    }}),'second');
  renamed.resolve();
  assert.equal(await pending,'first');
});

test('retains every provider requirement, HTTP failures and bounded diagnostic stages',async()=>{
  for(const field of Object.keys(valid)){
    const state={...valid};delete state[field];
    await assert.rejects(start(()=>Response.json(state)),/providers are not ready/);
  }
  await assert.rejects(start(()=>Response.json(valid,{status:503})),/HTTP 503 stage unreported/);
  await assert.rejects(start(()=>Response.json({stage:'postgres_read'})),/stage postgres_read/);
  await assert.rejects(start(()=>Response.json({stage:'unexpected-data'})),/stage unreported/);
  await assert.rejects(start(()=>new Response('malformed')),SyntaxError);
});

test('a failed workspace cancels and joins the private probe, retaining the original error',async()=>{
  for(const failure of ['workspace/create','workspace/rename']){
    let aborted=false;
    const phases=[];
    await assert.rejects(start((url,{signal})=>new Promise((resolve,reject)=>{
      signal.addEventListener('abort',()=>{aborted=true;reject(signal.reason);},{once:true});
    }),async method=>{
      if(method===failure)throw Error('workspace unavailable');
      return {workspace:{workspaceId:'one',title:'different'}};
    },stage=>phases.push(stage)),/workspace unavailable/);
    assert.equal(aborted,true);
    assert.equal(phases.at(-1),failure==='workspace/create'?'WORKSPACE_CREATE':'WORKSPACE_RENAME');
  }
});

test('an early probe rejection is observed while creation is pending, without retries',async()=>{
  let calls=0;
  const workspace=Promise.withResolvers();
  const pending=start(async()=>{calls++;throw Error('probe failed');},()=>workspace.promise);
  await new Promise(setImmediate);
  workspace.resolve(await create());
  await assert.rejects(pending,/probe failed/);
  assert.equal(calls,1);
  await assert.rejects(start(()=>{throw Error('probe failed');},async()=>{throw Error('create failed');}),/create failed/);
});

test('a slow workspace rechecks an expired successful read before activation',async t=>{
  const clock=new AbortController();
  const timer=t.mock.method(AbortSignal,'timeout',ms=>{
    assert.equal(ms,14000);
    return timer.mock.callCount()===0?clock.signal:new AbortController().signal;
  });
  let calls=0;
  const result=start(()=>++calls===1?ok():Response.json({stage:'postgres_read'},{status:503}),async()=>{
    await new Promise(setImmediate);
    clock.abort();
    return create();
  });
  await assert.rejects(result,/HTTP 503 stage postgres_read/);
  assert.equal(calls,2);
});
