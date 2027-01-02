// Local transport simulation for the unmodified source or packaged login adapter.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {createRequire} from 'node:module';
import {readFileSync, mkdtempSync, rmSync, realpathSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve, dirname} from 'node:path';
import {pathToFileURL} from 'node:url';
import {runInNewContext} from 'node:vm';

const root=resolve(process.env.MAIMI_TEST_INSTALLED_APP ?? join(import.meta.dirname,'../shell'));
const authPath=join(root,'maimi/company-auth/auth.cjs');
const sessionPath=join(root,'maimi/company-desktop-session.mjs');
const require=createRequire(import.meta.url);
const real=require(authPath);
const {signInAndStartCompanyNativeSession,prepareCompanyGateway}=await import(pathToFileURL(sessionPath));
const sessionPathname='/v1/desktop/auth/session';
const capability=()=>Response.json({protocol:1,remembered_login:true});
const offer=()=>Response.json({flow_id:'fixture',browser_url:real.GATEWAY+'/v1/desktop/auth/authorize',
  verification_code:'FFFF-1234',expires_in:300});
const unavailable=async()=>{throw TypeError('fetch failed');};

function desktop(primary,system=unavailable) {
  const calls=[];
  const channel=(type,send)=>async(url,opts)=>{
    const endpoint=new URL(url);
    assert.equal(endpoint.origin,real.GATEWAY);
    assert.equal(opts.redirect,'error');
    assert.equal(opts.credentials,'omit');
    assert.equal(opts.cache,'no-store');
    if(endpoint.pathname===sessionPathname){
      assert.equal(opts.body,undefined);
      assert.equal(new Headers(opts.headers).has('authorization'),false);
    }
    calls.push(type+' '+endpoint.pathname);
    return send(endpoint.pathname,opts);
  };
  const module={exports:{}};
  const localRequire=name=>{
    if (name==='./deployment.cjs') return {GATEWAY:real.GATEWAY, MODE:'company'};
    if (name==='electron') return {session:{fromPartition:()=>({fetch:channel('system',system)})}};
    if (name==='node:crypto'||name==='node:timers/promises') return require(name);
    throw Error('unexpected module');
  };
  runInNewContext(readFileSync(authPath,'utf8'),{module,require:localRequire,
    process:{platform:'win32',versions:{electron:'fixture'},type:'browser'},
    fetch:channel('primary',primary),AbortController,AbortSignal,URL,Date,performance,setTimeout,clearTimeout});
  return {api:module.exports,calls};
}

for(const overlap of [false,true])test('first sign-in consumes exactly one anonymous probe, overlap='+overlap,async t=>{
  const parent=realpathSync(tmpdir()), dir=mkdtempSync(join(parent,'maimi-login-probe-'));
  t.after(()=>{assert.equal(dirname(realpathSync(dir)),parent);rmSync(dir,{recursive:true,force:true});});
  const {api,calls}=desktop(async path=>{
    if(path===sessionPathname)return calls.length===1 ? capability() : Response.json({}, {status:503});
    if(path.endsWith('/start'))return offer();
    if(path.endsWith('/exchange'))return Response.json({token_type:'bearer',access_token:'fixture',
      expires_in:300,user:{user_no:'M00000000'}});
    if(path.endsWith('/models'))return Response.json({data:[{id:'fixture'}],default_model:'fixture'});
    throw Error('unexpected endpoint');
  });
  t.mock.method(globalThis,'fetch',async()=>{throw Error('no real network');});
  for(const name of ['prepareGateway','capabilities','jsonRequest','signIn'])t.mock.method(real,name,api[name]);
  const end=Error('stop before opening profile');
  const safeStorage={isEncryptionAvailable:()=>true,getSelectedStorageBackend:()=> 'fixture',
    encryptString:text=>Buffer.from(text),decryptString:buf=>buf.toString()};
  const gatewayCheck=overlap?prepareCompanyGateway(new AbortController().signal):undefined;
  if(overlap){
    assert.equal(await gatewayCheck,true);
    assert.deepEqual(calls,['primary '+sessionPathname]);
  }
  await assert.rejects(signInAndStartCompanyNativeSession({gatewayCheck,stateRoot:join(dir,'state'),safeStorage,
    openBrowser:async()=>{},onProfileReady(){throw end;}}),e=>e===end);
  assert.equal(calls.filter(x=>x.endsWith('/session')).length,1);
  assert.equal(calls.filter(x=>x.endsWith('/exchange')).length,1);
});

test('legacy JSON capability rejection keeps one-time browser sign-in available',async()=>{
  for(const status of [401,403,404,405]){
    const {api}=desktop(async()=>Response.json({detail:'desktop_session_invalid'},{status}));
    assert.equal(await api.prepareGateway(),false);
  }
});

test('a valid second route takes priority over a legacy response',async()=>{
  const {api,calls}=desktop(async()=>Response.json({detail:'Not Found'},{status:404}),
    async path=>path===sessionPathname?capability():Response.json({ok:true}));
  assert.equal(await api.prepareGateway(),true);
  assert.ok((await api.jsonRequest('/v1/personal-model/models',{token:'test'})).value.ok);
  assert.equal(calls.at(-1),'system /v1/personal-model/models');
});

test('non-JSON captive responses and malformed JSON report service, without issuing login',async()=>{
  for(const response of [()=>new Response('<html>',{status:403}),
    ()=>new Response('{bad',{headers:{'content-type':'application/json'}}),
    ()=>Response.json({protocol:'unexpected'})]){
    const {api,calls}=desktop(response,response);
    await assert.rejects(api.prepareGateway(),{message:'login-service'});
    assert.ok(calls.every(x=>x.endsWith(sessionPathname)));
  }
});

test('proxy-only path supports the login request; failed POST is never retried',async()=>{
  const {api,calls}=desktop(unavailable,async path=>{
    if(path===sessionPathname)return capability();
    throw TypeError('fetch failed');
  });
  await api.prepareGateway();
  await assert.rejects(api.signIn(async()=>assert.fail('no browser')),/fetch failed/);
  assert.deepEqual(calls,['primary '+sessionPathname,'system '+sessionPathname,'system /v1/desktop/auth/start']);
});

test('timeout while reading a response remains a timeout, cancellation stays cancelled',async()=>{
  for (const name of ['AbortError','TimeoutError']){
    const {api}=desktop(async()=>({status:200,json:async()=>{throw new DOMException('fixture',name);}}));
    await assert.rejects(api.jsonRequest('/test'),{name});
  }
});

test('expired authorization from the service points to a fresh login',async()=>{
  const {api}=desktop(async path=>path.endsWith('/start')?offer():
    Response.json({detail:'desktop_flow_unavailable'},{status:410}));
  await assert.rejects(api.signIn(async()=>{}),e=>api.loginProblem(e)==='expired');
});

test('time spent confirming counts toward login expiry; stale requests do not poll',async t=>{
  t.mock.timers.enable({apis:['Date'],now:100_000});
  const {api,calls}=desktop(async path=>{if(path.endsWith('/start'))return offer();throw Error('late exchange');});
  await assert.rejects(api.signIn(async()=>{t.mock.timers.tick(310_000);}),
    e=>api.loginProblem(e)==='expired');
  assert.equal(calls.length,1);
});

test('browser recovery is opt-in and ends on both successful exchange and denial',async t=>{
  t.mock.timers.enable({apis:['Date'],now:100_000});
  for(const capability of [undefined,'true',true]){
    for(const approved of [false,true]){
      let details;
      const {api,calls}=desktop(async path=>{
        if(path.endsWith('/start')){
          t.mock.timers.tick(15_000);
          return Response.json({...await offer().json(),browser_reopen:capability});
        }
        assert.equal(details.signal.aborted,false);
        return approved
          ?Response.json({token_type:'bearer',access_token:'fixture',expires_in:300,user:{user_no:'sample'}})
          :Response.json({detail:'desktop_flow_unavailable'},{status:410});
      });
      const deadline=Date.now()+300_000;
      const login=api.signIn(async(_,value)=>{details=value;});
      if(approved)await login;
      else await assert.rejects(login,e=>api.loginProblem(e)==='expired');
      assert.equal(details.expiresAt,deadline);
      assert.equal(details.canReopen,capability===true);
      assert.equal(details.signal.aborted,true);
      assert.equal(calls.length,2);
    }
  }
});

test('cancel during start never opens the browser',async()=>{
  const stop=new AbortController();
  const {api}=desktop(async()=>{stop.abort();return offer();});
  let opened=false;
  await assert.rejects(api.signIn(async()=>{opened=true;},{signal:stop.signal}),{name:'AbortError'});
  assert.equal(opened,false);
});

test('login and plugin distribution share the same chosen transport',()=>{
  const session=readFileSync(sessionPath,'utf8');
  const distribution=session.match(/distribution\s*=\s*createDistributionSync\(([^;]+)\);/);
  assert.match(distribution?.[1]||'',/fetchImpl\s*:\s*companyAuth\.gatewayFetch/);
});

test('invalid start response is diagnosed locally without opening a browser',async()=>{
  for(const response of [null,{}, {browser_url:'not a url'}, {browser_url:real.GATEWAY+'/wrong'}]){
    const {api}=desktop(async()=>Response.json(response));
    await assert.rejects(api.signIn(async()=>assert.fail('no browser')),e=>api.loginProblem(e)==='login-service');
  }
});

test('an unexpected 202 must stop instead of polling for five minutes',async()=>{
  const {api,calls}=desktop(async path=>path.endsWith('/start')?offer():Response.json({status:'failed'},{status:202}));
  await assert.rejects(api.signIn(async()=>{},{signal:AbortSignal.timeout(250)}),e=>api.loginProblem(e)==='login-service');
  assert.equal(calls.length,2);
});

test('a pre-cancelled login sends no capability request',async()=>{
  const {api,calls}=desktop(capability);
  await assert.rejects(api.prepareGateway(AbortSignal.abort()),{name:'AbortError'});
  assert.equal(calls.length,0);
});

test('inactive browser proxy and working default route do not force an extra lookup',async()=>{
  const {api,calls}=desktop(capability);
  await api.prepareGateway();
  assert.deepEqual(calls,['primary '+sessionPathname]);
});

test('a denied probe plus a genuine service outage never starts enrollment',async()=>{
  const {api,calls}=desktop(async()=>Response.json({detail:'Not Found'},{status:404}),
    async()=>Response.json({detail:'Unavailable'},{status:503}));
  await assert.rejects(api.prepareGateway(),{message:'login-service'});
  assert.equal(calls.length,2);
});
test('the active workspace self-check uses the same selected gateway path',()=>{
  const session=readFileSync(sessionPath,'utf8');
  const check=session.match(/selfCheck\s*:\s*\(\)\s*=>\s*desktopSelfCheck\(\{([^;]+?)\}\)/);
  assert.match(check?.[1]||'',/request\s*:\s*companyAuth\.gatewayFetch/);
});
