import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {readFileSync,mkdtempDisposableSync,mkdirSync,copyFileSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import * as plugin from '../shell/maimi/managed-plugin-source/desktop-pilot/index.mjs';
import {publicCatalog} from '../shell/maimi/managed-plugin-source/policy.mjs';
import {managedPluginProfile} from '../shell/maimi/managed-plugin-source/profile.mjs';
import {createDistributedRuntime} from '../shell/maimi/distributed-runtime.mjs';
import {createPilotCore,TOOLS} from '../shell/maimi/managed-plugin-source/desktop-pilot/core/pilot-core.mjs';

const root=process.env.MAIMI_TEST_DSH_ROOT;
const {name}=plugin;
const manifest=JSON.parse(readFileSync(new URL('../shell/maimi/managed-plugin-source/desktop-pilot/package.json',import.meta.url)));
const config={surface:'desktop',runtimeRoot:root,grantMode:'skill_grant'};

test('bundled on Windows, absent on web, no unattended mode',async()=>{
  for(const surface of ['web','desktop']){
    const records=managedPluginProfile({surface})[0].insert.filter(p=>p.id===name);
    const expected=Number(surface==='desktop');
    assert.equal(records.length,expected);
    assert.equal(publicCatalog(surface).plugins.filter(r=>r.name===name).length,expected);
    if(expected)assert.equal(records[0].config.grantMode,'skill_grant');
  }
  await assert.rejects(plugin.apply({},{surface:'web'}),/DESKTOP_ONLY/);
  await assert.rejects(plugin.apply({},{...config,grantMode:'always'}),/INVALID_POLICY|WINDOWS_X64_ONLY/);
});

test('core checks authorization and integrity before process creation',async()=>{
  // Intentionally invalid engine. These checks never start the native binary.
  const enginePath=new URL('desktop-pilot.test.mjs',import.meta.url);
  for(const allow of [false,true]){
    const core=createPilotCore({enginePath,engineSha256:'0'.repeat(64),authorized:async()=>allow});
    await assert.rejects(core.callTool('pilot_status'),allow?/PILOT_ENGINE_INTEGRITY/:/PILOT_CLOSED/);
    assert.equal(core.getReadiness().engine_running,false);
    core.shutdown();
  }
});

test('real Cordis skill, loader and MCP calls remain gated across sync/revoke/re-grant',
  {skip:!root||process.platform!=='win32'||process.arch!=='x64'},async t=>{
  const req=createRequire(join(root,'package.json'));
  const load=n=>import(pathToFileURL(req.resolve('@deepseek-ai/'+n)));
  const {Context}=await load('cordis');
  const {SkillRegistry}=await load('dsh-skill');
  const ctx=new Context();
  await ctx.plugin(SkillRegistry).await();
  const tools=new Map();
  const routes=new Map();
  ctx.provide('tools',{register(def){tools.set(def.name,def);return ()=>tools.delete(def.name);}});
  ctx.provide('connection',{fetch:{register(def){routes.set(def.path,def);return ()=>routes.delete(def.path);}}});
  const runtime=createDistributedRuntime(ctx);
  t.after(async()=>{await runtime.close();await ctx.fiber.dispose();});
  const fiber=ctx.plugin(plugin,config);
  await fiber.await();
  const ready=async()=> (await (await routes.get('/api/maimi/plugins/desktop-pilot-readiness').fetch()).json());
  assert.equal((await ctx.skills.get(name))?.provider,name);
  assert.equal((await ready()).ready,false);
  assert.equal(tools.size,0);
  ctx.emit('maimi/pilot-access',true);
  assert.equal((await ready()).ready,false);
  const row={plugin_key:name,kind:'skill',name,description:'Synthetic',version:manifest.version,sha256:manifest.maimi.grantSha256};
  const install=r=>runtime.execute({action:'install',row:r,content:'Synthetic grant'});
  await assert.rejects(install({...row,sha256:'0'.repeat(64)}),/COMPANY_PILOT_RELEASE_INVALID/);
  assert.equal((await ready()).ready,false);
  await install(row);
  assert.equal((await ready()).ready,true);
  const exec={agent:{id:'offline'},signal:new AbortController().signal};
  const loader=tools.get('mcp__'+name+'__load_tools');
  await loader.execute({tools:TOOLS.map(t=>t.name)},exec);
  assert.equal(tools.size,9);
  const status=tools.get('pilot_status');
  const stop=tools.get('pilot_stop');
  const api=routes.get('/api/maimi/plugins/desktop-pilot-control');
  assert.deepEqual(api.methods,['POST']);
  const control=(body,extra={})=>api.fetch(new Request('http://localhost'+api.path,{
    method:'POST',headers:{'X-Maimi-Pilot':'1','Content-Type':'application/json',...extra},
    body:JSON.stringify(body)
  }));
  for(const [body,headers,status] of [
    [{action:'pause'},{'X-Maimi-Pilot':''},403],
    [{action:'pause'},{'Content-Type':'text/plain'},403],
    [{action:'pause'},{Origin:'https://external.invalid'},403],
    [{action:'pause'},{'Sec-Fetch-Site':'cross-site'},403],
    [{action:'start'},{},400],[{action:'stop',args:{}},{},400],
    [{action:'pause',note:'x'.repeat(128)},{},400],
  ])assert.equal((await control(body,headers)).status,status);
  assert.equal((await ready()).paused,false);
  const paused=await (await control({action:'pause'})).json();
  assert.equal(paused.paused,true);
  assert.equal(paused.engine_running,false);
  for(const field of ['boundCount','remainingSeconds','completed'])assert.equal(paused[field],0);
  for(const field of ['tool','app'])assert.equal(paused[field],'');
  const bind=tools.get('pilot_bind_window');
  await assert.rejects(bind.execute({hwnds:['0x1']},exec),/PILOT_PAUSED/);
  // A queued call from the paused interval must never run on resume.
  await assert.rejects(stop.execute({},exec),/PILOT_PAUSED/);
  assert.equal((await ready()).paused,true);
  const queued=assert.rejects(bind.execute({hwnds:['0x1']},exec),/PILOT_PAUSED/);
  const resumed=await (await control({action:'resume'})).json();
  await queued;
  assert.equal(resumed.resumed,true);
  assert.equal((await ready()).resumed,true);
  assert.equal(resumed.stopFailed,false);
  assert.equal(resumed.paused,false);
  assert.equal(resumed.engine_running,false);
  await assert.rejects(bind.execute({hwnds:['0x1']},exec),/WINDOW_SELECTION_REQUIRED/);
  const finished=await (await control({action:'stop'})).json();
  assert.equal(finished.last,'stopped');
  assert.equal(finished.resumed,false);
  const turnPending=assert.rejects(status.execute({},exec),/PILOT_CANCELLED/);
  ctx.emit('agent/turn-stopping',{agent:exec.agent});
  await turnPending;
  // Stop is synchronous even while a previous call is awaiting skills.get.
  const interrupted=assert.rejects(status.execute({},exec),/PILOT_CANCELLED/);
  await stop.execute({},exec);
  await interrupted;
  assert.match(JSON.stringify(await status.execute({},exec)),/engine_running/);
  assert.match(JSON.stringify(await tools.get('pilot_stop').execute({},exec)),/停止/);
  assert.equal((await ready()).engine_running,false);
  await runtime.execute({action:'remove',row});
  assert.equal((await ready()).ready,false);
  assert.equal(tools.size,0);
  await assert.rejects(status.execute({},exec),/NOT_GRANTED/);
  await install(row);
  assert.equal((await ready()).ready,true);
  await assert.rejects(status.execute({},exec),/NOT_GRANTED/);
  await assert.rejects(stop.execute({},exec),/NOT_GRANTED/);
  await runtime.close();
  assert.equal(tools.size,0);
  await fiber.dispose();
  assert.equal(routes.size,0);
  assert.equal(await ctx.skills.get(name),undefined);
});

test('missing or damaged engine cannot acknowledge a grant or publish tools',
  {skip:!root||process.platform!=='win32'||process.arch!=='x64'},async t=>{
  const fixture=mkdtempDisposableSync(join(tmpdir(),'maimi-incomplete-pilot-'));
  t.after(()=>fixture.remove());
  for(const sub of ['core','bin'])mkdirSync(join(fixture.path,sub));
  for(const rel of ['index.mjs','core/pilot-core.mjs','SKILL.md','package.json']){
    copyFileSync(new URL('../shell/maimi/managed-plugin-source/desktop-pilot/'+rel,import.meta.url),join(fixture.path,rel));
  }
  const incomplete=await import(pathToFileURL(join(fixture.path,'index.mjs')));
  const req=createRequire(join(root,'package.json'));
  const load=n=>import(pathToFileURL(req.resolve('@deepseek-ai/'+n)));
  const {Context}=await load('cordis');
  const {SkillRegistry}=await load('dsh-skill');
  const ctx=new Context();
  await ctx.plugin(SkillRegistry).await();
  let registrations=0;
  ctx.provide('tools',{register(){registrations++;return ()=>{};}});
  const runtime=createDistributedRuntime(ctx);
  t.after(async()=>{await runtime.close();await ctx.fiber.dispose();});
  await ctx.plugin(incomplete,config).await();
  const row={plugin_key:name,kind:'skill',name,description:'Fixture',version:manifest.version,sha256:manifest.maimi.grantSha256};
  for(const damaged of [false,true]){
    if(damaged)writeFileSync(join(fixture.path,'bin','maimi-pilot-engine.exe'),'Not executable');
    await assert.rejects(runtime.execute({action:'install',row,content:'Fixture'}),/COMPANY_PILOT_NOT_READY/);
    assert.equal(registrations,0);
    assert.equal(await ctx.skills.get('company-'+name),undefined);
  }
});

test('real DSH scopes isolate sessions and reject an in-flight lookup when the requesting scope closes',
  {skip:!root||process.platform!=='win32'||process.arch!=='x64'},async t=>{
  const req=createRequire(join(root,'package.json'));
  const load=n=>import(pathToFileURL(req.resolve('@deepseek-ai/'+n)));
  const {Context}=await load('cordis');
  const {SkillRegistry}=await load('dsh-skill');
  const {SessionDataService}=await load('dsh-session-data');
  const {SessionProjectionRegistry}=await load('dsh-session-projection');
  const {SystemPrompt}=await load('dsh-system-prompt');
  const {ToolsService,projectToolSchema}=await load('dsh-tools');
  const registry=await load('dsh-tool-registry-native');
  const ctx=new Context();
  const runtime=createDistributedRuntime(ctx);
  t.after(async()=>{await runtime.close();await ctx.fiber.dispose();});
  for(const service of [SkillRegistry,SessionDataService,SessionProjectionRegistry,SystemPrompt,ToolsService,registry]){
    await ctx.plugin(service).await();
  }
  await ctx.plugin(plugin,config).await();
  const row={plugin_key:name,kind:'skill',name,description:'Fixture',version:manifest.version,sha256:manifest.maimi.grantSha256};
  await runtime.execute({action:'install',row,content:'Fixture'});
  const scope=()=>({agent:{id:'same-display-id'},signal:new AbortController().signal});
  const first=scope(),second=scope();
  const request=async(exec,names)=>{
    const loader=ctx.tools.get('mcp__'+name+'__load_tools',exec.agent);
    await loader.execute({tools:names},exec);
  };
  await request(first,TOOLS.map(s=>s.name));
  for(const item of ctx.tools.getAll(first.agent))projectToolSchema(item,false);
  assert.equal(ctx.tools.getAll(first.agent).length,TOOLS.length+1);
  assert.equal(ctx.tools.get('pilot_status',second.agent),undefined);
  await request(second,['pilot_status']);
  const read=ctx.tools.get('pilot_status',first.agent);
  const stop=ctx.tools.get('pilot_stop',first.agent);
  // Status is synthetic while idle. This test never needs native window access.
  const pending=assert.rejects(read.execute({},first),/PILOT_CANCELLED/);
  ctx.emit('agent/disposed',{agent:first.agent});
  await pending;
  await assert.rejects(stop.execute({},first),/PILOT_CANCELLED/);
  const current=ctx.tools.get('pilot_status',second.agent);
  assert.match(JSON.stringify(await current.execute({},second)),/engine_running/);
  await runtime.execute({action:'remove',row});
  assert.equal(ctx.tools.getAll(second.agent).length,0);
  await assert.rejects(current.execute({},second),/NOT_GRANTED/);
});
