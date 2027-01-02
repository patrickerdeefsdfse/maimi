import test from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdtemp,readFile,readdir,rmdir,unlink,writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {digest} from '../shell/maimi/distributed-packages.mjs';
import {createDistributedRuntime,isPilotRelease} from '../shell/maimi/distributed-runtime.mjs';
import {createDistributionSync} from '../shell/maimi/distributed-sync.mjs';

const root=process.env.MAIMI_TEST_DSH_ROOT;
const key='maimi-desktop-pilot';
const pilot=JSON.parse(await readFile(new URL('../native/desktop-pilot/manifest.json',import.meta.url)));
const primary=process.env.MAIMI_TEST_PRIMARY_RUNTIME;
const pkg=async file=>JSON.parse(await readFile(new URL(file+'/desktop-pilot/package.json',import.meta.url)));
const approved=(await pkg('../shell/maimi/managed-plugin-source')).maimi.grantSha256;
const normal={...pilot,plugin_key:'regular-example',name:'Example'};

async function fixtureHome(t){
  const home=await mkdtemp(join(tmpdir(),'pilot-session-'));
  t.after(async()=>{
    for(const file of await readdir(home))await unlink(join(home,file));
    await rmdir(home);
  });
  return home;
}

async function buildGrant(home){
  const zipFile=join(home,'grant.zip');
  execFileSync(join(primary,'dependencies','python','python.exe'),['-I','-B','-X','utf8',
    fileURLToPath(new URL('../native/desktop-pilot/build-skill.py',import.meta.url)),zipFile]);
  const grant=await readFile(zipFile);
  assert.equal(digest(grant),approved);
  return grant;
}

test('host pin agrees with both copies of the managed plugin',async()=>{
  const runtime=await pkg('../runtime/plugins/managed/runtime');
  assert.equal(runtime.maimi.grantSha256,approved);
  assert.equal(runtime.version,pilot.version);
  assert.equal(runtime.name,key);
  assert.ok(isPilotRelease({...pilot,sha256:approved}));
  assert.ok(!isPilotRelease({...pilot,sha256:'0'.repeat(64)}));
});

test('pilot rejects a different release, including a native package with the same key',async()=>{
  const runtime=createDistributedRuntime({});
  for(const change of [{version:'1.0.0'},{kind:'native'},{sha256:'invalid'},{sha256:'0'.repeat(64)}]){
    const row={...pilot,sha256:approved,...change};
    await assert.rejects(runtime.execute({action:'install',row}),/PILOT_RELEASE_INVALID/);
  }
  await runtime.close();
});

test('a cached success is never replayed without a fresh installation',async t=>{
  const home=await mkdtemp(join(tmpdir(),'pilot-cache-'));
  const row={...pilot,sha256:approved,package_url:'/v1/plugins/distribution/'+key+'/1.1.0/package?client=desktop'};
  await writeFile(join(home,'company-plugin-receipts.v1.json'),JSON.stringify({
    schema:1,known:[row],pending:[{row,status:'installed'}]
  }));
  let now=1_800_000_000_000;
  const reports=[];
  const sync=createDistributionSync({home,runtimeRoot:home,now:()=>now,
    getAuthorization:()=>({token:'fixture',expiresAt:now+60_000}),
    apply:async()=>assert.fail('no live installation'),
    fetchImpl:async(url,options)=>{
      assert.equal(options.headers['X-Maimi-Pilot-Policy'],'local-task-v2');
      if(url.endsWith('/distribution?client=desktop')){
        // Another item loses its connection before Pilot can be installed.
        const other={...normal,sha256:'a'.repeat(64),package_url:'/v1/plugins/distribution/regular-example/1.1.0/package?client=desktop'};
        return Response.json({items:[other,row]});
      }
      if(url.endsWith('/receipt')){
        reports.push(JSON.parse(options.body));
        return Response.json({});
      }
      throw Error('offline');
    }});
  t.after(async()=>{
    await sync.stop();
    for(const file of await readdir(home))await unlink(join(home,file));
    await rmdir(home);
  });
  await sync.refresh();
  assert.equal(reports.some(r=>r.plugin_key===key && r.status==='installed'),false);
});

test('verified ZIP controls real DSH registration, revoke, sync errors and recovery',{skip:!root||!primary},async t=>{
  const req=createRequire(join(root,'package.json'));
  const load=name=>import(pathToFileURL(req.resolve('@deepseek-ai/'+name)));
  const {Context}=await load('cordis');
  const {SkillRegistry}=await load('dsh-skill');
  const ctx=new Context();
  await ctx.plugin(SkillRegistry).await();
  let ready=true;
  const access=[];
  ctx.on('maimi/pilot-access',(enabled,accept)=>{
    access.push(enabled);
    if(enabled && ready!==undefined)accept(Promise.resolve(ready));
  });
  const runtime=createDistributedRuntime(ctx);
  const home=await mkdtemp(join(tmpdir(),'pilot-grant-'));
  const archives=new Map();
  const grant=await buildGrant(home);
  const pack=(manifest,zip=Buffer.from(req('fflate').zipSync({
      'manifest.json':Buffer.from(JSON.stringify(manifest)),'SKILL.md':Buffer.from('# Synthetic fixture')
    })))=>{
    const package_url='/v1/plugins/distribution/'+manifest.plugin_key+'/'+manifest.version+'/package?client=desktop';
    archives.set(package_url,zip);
    return {...manifest,package_url,sha256:digest(zip)};
  };
  const p=pack(pilot,grant), other=pack(normal), reports=[];
  let staleOnFallback=false;
  let now=1_800_000_000_000, items=[p,other], status=200, receiptStatus=200, delay=0;
  const stale=pack({...pilot,version:'1.0.0'});
  await writeFile(join(home,'company-plugin-receipts.v1.json'),JSON.stringify({
    schema:1,known:[],pending:[{row:stale,status:'removed'}]
  }));
  const sync=createDistributionSync({home,runtimeRoot:root,gatewayOrigin:'http://127.0.0.1:9',testOnly:true,
    now:()=>now,getAuthorization:()=>({token:'fixture',expiresAt:now+60_000}),
    apply:action=>runtime.execute(action),
    fetchImpl:async(url,options)=>{
      assert.equal(options.headers['X-Maimi-Pilot-Policy'],'local-task-v2');
      const {pathname,search}=new URL(url);
      if(pathname.endsWith('/distribution')){
        now+=delay;
        return Response.json({items},{status});
      }
      if(pathname.endsWith('/receipt')){
        const body=JSON.parse(options.body);
        reports.push(body);
        if(body.version===stale.version && body.status==='removed')
          return Response.json({detail:'plugin_release_unavailable'},{status:404});
        if(staleOnFallback&&body.plugin_key===key&&body.status==='installed'&&body.device_id){
          now+=60_000;
          return Response.json({},{status:422});
        }
        if(body.plugin_key===key && body.status==='installed' && receiptStatus!==200)
          return Response.json({detail:'plugin_receipt_scope'},{status:receiptStatus});
        return Response.json({});
      }
      if(pathname.includes('/offline-example/'))throw Error('offline');
      return new Response(archives.get(pathname+search));
    }});
  t.after(async()=>{
    await sync.stop();await runtime.close();await ctx.fiber.dispose();
    for(const file of await readdir(home))await unlink(join(home,file));
    await rmdir(home);
  });
  const get=()=>ctx.skills.get('company-'+key);
  const regular=()=>ctx.skills.get('company-'+normal.plugin_key);
  await sync.refresh();
  const skill=await get();
  assert.equal(reports.filter(r=>r.plugin_key===key && r.status==='installed' && r.usable).length,1);
  assert.equal(skill.provider,'maimi-company');
  assert.equal(skill.source,'runtime');
  assert.deepEqual(skill.metadata,{displayName:pilot.name,version:'1.1.0',sha256:p.sha256});
  assert.notEqual(skill.metadata.sha256,digest(skill.content));
  assert.equal((await regular()).metadata.sha256,undefined);

  status=503;now+=1;
  await assert.rejects(sync.refresh(),/DISTRIBUTION_HTTP_FAILED/);
  assert.equal(await get(),undefined);
  assert.ok(await regular());
  status=200;receiptStatus=403;
  await sync.refresh();
  assert.equal(await get(),undefined);
  receiptStatus=200;
  await sync.refresh();
  assert.equal((await get()).metadata.sha256,p.sha256);
  items=[other];
  await sync.refresh();
  assert.equal(await get(),undefined);
  items=[p,other];
  await sync.refresh();
  assert.ok(await get());
  items=[p,other,pack({...normal,plugin_key:'offline-example'})];
  await sync.refresh();
  assert.equal(await get(),undefined);
  assert.ok(await regular());
  items=[p,other];
  await sync.refresh();
  assert.ok(await get());
  delay=60_000;
  await sync.refresh();
  assert.equal(await get(),undefined);
  delay=0;
  await sync.refresh();
  assert.ok(await get());
  reports.length=0;
  items=[pack(pilot),other]; // Consistent catalog and ZIP with a different digest.
  await sync.refresh();
  assert.equal(await get(),undefined);
  assert.ok(!reports.some(r=>r.plugin_key===key && r.status==='installed'));
  items=[pack(pilot,grant),other];
  staleOnFallback=true;
  reports.length=0;
  await sync.refresh();
  assert.equal(await get(),undefined);
  assert.equal(reports.filter(r=>r.plugin_key===key && r.status==='installed').length,1);
  staleOnFallback=false;
  await sync.refresh();
  assert.ok(await get());
  items=[pack({...pilot,version:'1.2.0'}),other];
  await sync.refresh();
  assert.equal(await get(),undefined);
  assert.ok(await regular());
  status=503;now+=180_000;
  await assert.rejects(sync.refresh(),/DISTRIBUTION_HTTP_FAILED/);
  assert.equal(await regular(),undefined);
  items=[pack(pilot,grant)];status=200;
  ready=false;
  reports.length=0;
  await sync.refresh();
  assert.equal(await get(),undefined);
  assert.deepEqual(access.slice(-2),[true,false]);
  assert.deepEqual(reports.filter(r=>r.plugin_key===key).map(r=>[r.status,r.usable]),[['failed',false]]);
  ready=true;
  now+=120_000;
  await sync.refresh();
  assert.ok(await get());
  await sync.stop();
  assert.equal(await get(),undefined);
  assert.equal(access.at(-1),false);
  ready=undefined;
  await assert.rejects(runtime.execute({action:'install',row:p,content:'fixture'}),/PILOT_NOT_READY/);
  assert.equal(await get(),undefined);
  assert.deepEqual(access.slice(-2),[true,false]);
  ready=new Promise(()=>{});
  await assert.rejects(runtime.execute({action:'install',row:p,content:'fixture'}),/PILOT_NOT_READY/);
  assert.equal(await get(),undefined);
  assert.deepEqual(access.slice(-2),[true,false]);
  const started=Promise.withResolvers();
  ctx.on('maimi/pilot-access',enabled=>{if(enabled)started.resolve();});
  const installing=runtime.execute({action:'install',row:p,content:'fixture'});
  await started.promise;
  const closing=runtime.close();
  await assert.rejects(installing,/PILOT_NOT_READY/);
  await closing;
  assert.equal(await get(),undefined);
  assert.deepEqual(access.slice(-2),[true,false]);
});

test('desktop host sessions recover the next poll after a dropped grant download',{skip:!root||!primary},async t=>{
  const home=await fixtureHome(t);
  const zip=await buildGrant(home);
  let now=1_800_000_000_000,offline=true,downloads=0,live=false;
  const auth={token:'synthetic',user:{user_no:'M' + '1'.repeat(8)},expiresAt:now+900_000};
  const row={...pilot,sha256:approved,package_url:'/v1/plugins/distribution/'+key+'/1.1.0/package?client=desktop'};
  const reports=[];
  const sync=createDistributionSync({home,runtimeRoot:root,now:()=>now,getAuthorization:()=>auth,
    apply:async action=>{live=action.action==='install';return {type:'apply-distribution',requestId:1};},
    fetchImpl:async(url,options)=>{
      assert.equal(options.headers['X-Maimi-Pilot-Policy'],'local-task-v2');
      if(url.endsWith('/distribution?client=desktop'))return Response.json({items:[row]});
      if(url.endsWith('/receipt')){
        const report=JSON.parse(options.body);
        reports.push(report.status);
        return Response.json({saved:true,status:report.status});
      }
      downloads++;
      if(offline)throw new TypeError('fixture lost transport');
      return new Response(zip);
    }});
  t.after(()=>sync.stop());
  await sync.refresh();
  assert.equal(live,false);
  assert.deepEqual(reports,['failed']);
  now+=60_000;
  offline=false;
  await sync.refresh();
  assert.equal(downloads,2,'fresh authorized catalog should retry a transient grant download');
  assert.equal(live,true);
  assert.deepEqual(reports,['failed','installed']);
  await sync.stop();
});

test('account homes, in-place renewal, logout, re-entry and expiry follow the native host contract',
  {skip:!root||!primary},async t=>{
  const {createSessionExpiry}=createRequire(import.meta.url)('../shell/maimi/company-auth/auth.cjs');
  const req=createRequire(join(root,'package.json'));
  const load=name=>import(pathToFileURL(req.resolve('@deepseek-ai/'+name)));
  const {Context}=await load('cordis');
  const {SkillRegistry}=await load('dsh-skill');
  const firstHome=await fixtureHome(t), secondHome=await fixtureHome(t);
  const zip=await buildGrant(firstHome);
  const row={...pilot,sha256:approved,package_url:'/v1/plugins/distribution/'+key+'/1.1.0/package?client=desktop'};
  let now=1_800_000_000_000,logins=0;
  async function login(home,userNo,granted){
    const ctx=new Context();
    await ctx.plugin(SkillRegistry).await();
    ctx.on('maimi/pilot-access',(enabled,accept)=>{if(enabled)accept(Promise.resolve(true));});
    const runtime=createDistributedRuntime(ctx);
    const auth={token:'fixture-'+(++logins),user:{user_no:userNo},expiresAt:now+90_000,renewal:{}};
    let active=true,requestId=0;
    const counts={catalog:0,downloads:0,reports:[],expired:false};
    const expiry=createSessionExpiry({now:()=>now,setTimer:()=>1,clearTimer:()=>{},
      renew:async target=>{assert.equal(target,auth);return now+900_000;},
      onExpire:()=>{counts.expired=true;}});
    expiry.arm(auth);
    const sync=createDistributionSync({home,runtimeRoot:root,now:()=>now,
      getAuthorization:()=>active?auth:null,
      apply:async action=>{
        const message=JSON.parse(JSON.stringify({type:'apply-distribution',requestId:++requestId,action}));
        await runtime.execute(message.action);
        if(!active)throw Error('NATIVE_HOST_STOPPING');
        return {type:message.type,requestId:message.requestId};
      },
      fetchImpl:async(url,options)=>{
        assert.equal(options.headers['X-Maimi-Pilot-Policy'],'local-task-v2');
        assert.equal(options.headers.Authorization,'Bearer '+auth.token);
        if(url.endsWith('/distribution?client=desktop')){
          counts.catalog++;
          return Response.json({items:granted?[row]:[]});
        }
        if(url.endsWith('/receipt')){
          const report=JSON.parse(options.body);
          counts.reports.push(report);
          return Response.json({saved:true,status:report.status});
        }
        counts.downloads++;
        return new Response(zip);
      }});
    const get=()=>ctx.skills.get('company-'+key);
    async function logout(){
      expiry.clear();
      // Main closes admission and rejects outstanding controls, then closes the child.
      const stopping=sync.stop();
      active=false;
      await runtime.close();
      await stopping;
      assert.equal(await get(),undefined);
      await ctx.fiber.dispose();
    }
    return {auth,counts,expiry,sync,get,logout};
  }
  const first=await login(firstHome,'M' + '1'.repeat(8),true);
  const pending=first.sync.refresh();
  assert.equal(first.sync.refresh(),pending);
  await pending;
  assert.ok(await first.get());
  const device=first.counts.reports[0].device_id;
  const originalDeadline=first.auth.expiresAt;
  now+=60_000;
  await first.expiry.refresh();
  assert.ok(first.auth.expiresAt>originalDeadline);
  now=originalDeadline+1;
  await first.sync.refresh();
  assert.ok(await first.get());
  assert.equal(first.counts.downloads,1);
  assert.equal(first.counts.reports.length,1);
  await first.logout();
  await first.sync.refresh();
  assert.equal(first.counts.catalog,2);

  const other=await login(secondHome,'M' + '2'.repeat(8),false);
  await other.sync.refresh();
  assert.equal(await other.get(),undefined);
  assert.equal(other.counts.downloads,0);
  assert.deepEqual(other.counts.reports,[]);
  await other.logout();

  const reentry=await login(firstHome,'M' + '1'.repeat(8),true);
  assert.equal(await reentry.get(),undefined);
  await reentry.sync.refresh();
  assert.ok(await reentry.get());
  assert.equal(reentry.counts.downloads,1);
  assert.equal(reentry.counts.reports[0].device_id,device);
  now=reentry.auth.expiresAt;
  assert.ok(reentry.expiry.check());
  assert.ok(reentry.counts.expired);
  await reentry.sync.refresh();
  assert.equal(await reentry.get(),undefined);
  assert.equal(reentry.counts.catalog,1);
  await reentry.logout();
  const ledger=await readFile(join(firstHome,'company-plugin-receipts.v1.json'),'utf8');
  assert.ok(!ledger.includes(first.auth.token) && !ledger.includes(reentry.auth.token));
});
