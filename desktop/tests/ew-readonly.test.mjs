import assert from 'node:assert/strict';
import test from 'node:test';
import path from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {readFile} from 'node:fs/promises';
import {createCompanyModelBridge} from '../shell/maimi/company-model-bridge.mjs';
import {installEwTools} from '../shell/maimi/ew-tools.mjs';

const keys = ['material-selection','enterprise-knowledge','material-alternatives','datasheet-assistant',
  'bom-draft','bom-optimization','knowledge-authoring','ew-case-search','component-compare','technical-research'];
const account = {owner:'fixture',generation:1,token:'fixture-session',expiresAt:Date.now()+60000,models:[]};

test('only named employee connectors pass the parent bridge; switching identity discards results',async()=>{
  const calls=[];
  let owner=account;
  const bridge=await createCompanyModelBridge({gatewayOrigin:'http://127.0.0.1:9',testOnly:true,getAuthorization:()=>owner,
    fetchImpl:async(url,options)=>{
      calls.push({url,options});
      if(url.endsWith('/catalog'))return Response.json({items:[{plugin_key:'web-search'},{plugin_key:'material-selection'}]});
      owner={...owner,generation:2};
      return Response.json({status:'completed',result:{}});
    }});
  try {
    const headers={authorization:'Bearer '+bridge.capability,'content-type':'application/json'};
    const get=await fetch(bridge.origin+'/v1/ew/catalog',{headers});
    assert.deepEqual(await get.json(),{items:[{plugin_key:'material-selection'}]});
    assert.equal(calls[0].options.headers.authorization,'Bearer '+account.token);
    const post=body=>fetch(bridge.origin+'/v1/ew/invoke',{method:'POST',headers,body:JSON.stringify(body)});
    assert.equal((await post({connector:'web-search',action:'web_read',arguments:{}})).status,400);
    assert.equal(calls.length,1);
    assert.equal((await post({connector:'material-selection',action:'categories',arguments:{}})).status,401);
    assert.equal(calls.length,2);
  } finally { await bridge.close(); }
});

test('EW identity failures are local, status-bound and never echo raw provider errors',async()=>{
  let code = 'ew_login_unverified', status = 403;
  const bridge = await createCompanyModelBridge({gatewayOrigin:'http://127.0.0.1:9',testOnly:true,getAuthorization:()=>account,
    fetchImpl:async()=>Response.json({detail:'private-fixture'}, {status,headers:{'X-Maimi-EW-Error':code}})});
  const headers={authorization:'Bearer '+bridge.capability,'content-type':'application/json'};
  const run=async(listing=false)=>{
    const options=listing?{headers}:{headers,method:'POST',body:JSON.stringify({connector:'material-selection',action:'categories',arguments:{}})};
    const response=await fetch(bridge.origin+'/v1/ew/'+(listing?'catalog':'invoke'),options);
    assert.equal(response.status,status);
    const {detail}=await response.json();
    assert.doesNotMatch(detail,/private-fixture/);
    return detail;
  };
  try {
    assert.match(await run(),/物料访问身份/);
    assert.doesNotMatch(await run(true),/物料访问身份/);
    status=401;
    assert.doesNotMatch(await run(),/物料访问身份/);
    code='ew_login_expired';
    assert.match(await run(),/重新登录/);
    status=502;code='ew_material_tls_expired';
    assert.match(await run(),/证书已过期.*未经 EW 核验.*停止重复调用/);
    assert.doesNotMatch(await run(true),/证书已过期/);
    code='ew_material_tls_invalid';
    assert.match(await run(),/证书校验失败/);
    status=403;
    assert.doesNotMatch(await run(),/证书校验失败/);
    status=503;code='not_known';
    assert.match(await run(),/暂不可用/);
  } finally { await bridge.close(); }
});

test('desktop and cloud publish the same skill instructions',async()=>{
  for(const key of keys){
    const desktop=await readFile(new URL('../shell/maimi/ew-skills/'+key+'/SKILL.md',import.meta.url),'utf8');
    const worker=await readFile(new URL('../../server/worker/dsh/toolkit/skills/'+key+'/SKILL.md',import.meta.url),'utf8');
    assert.equal(desktop,worker);
  }
});

test('installed DSH runtime discovers only granted slash commands, isolates agent tools and handles revoke', {
  skip:!process.env.MAIMI_TEST_DSH_ROOT,
},async()=>{
  const root=process.env.MAIMI_TEST_DSH_ROOT;
  const req=createRequire(path.join(root,'package.json'));
  const load=p=>import(pathToFileURL(req.resolve('@deepseek-ai/'+p)));
  const {Context}=await load('cordis');
  const {SkillRegistry}=await load('dsh-skill');
  const ctx=new Context();
  const allowed=new Set(keys);
  const calls=[];
  const bridge=await createCompanyModelBridge({getAuthorization:()=>account,gatewayOrigin:'http://127.0.0.1:9',testOnly:true,
    fetchImpl:async(url,options)=>{
      if(url.endsWith('/catalog'))return Response.json({items:[...allowed].map(plugin_key=>({plugin_key,status:'ready'}))});
      const {connector,action,arguments:args}=JSON.parse(options.body);
      calls.push({connector,action,arguments:args});
      return allowed.has(connector)?Response.json({status:'completed',result:{rows:[]}}):Response.json({detail:'未获权限'},{status:403});
    }});
  const previous=process.env.MAIMI_LOCAL_MODEL_TOKEN;
  process.env.MAIMI_LOCAL_MODEL_TOKEN=bridge.capability;
  try{
    for (const plugin of [SkillRegistry,(await load('dsh-session-data-persisted')).default,(await load('dsh-session-projection')).default,(await load('dsh-system-prompt')).default,(await load('dsh-tools')).default,await load('dsh-tool-registry-native')]) await ctx.plugin(plugin).await();
    await installEwTools(ctx,root,bridge.origin+'/v1');
    assert.deepEqual((await ctx.skills.list()).map(x=>x.name).sort(),[...keys].sort());
    assert.ok((await ctx.skills.get(keys[0])).content.includes('search_datasheets'));
    const a={}, b={};
    const invoke=(agent,name,args)=>ctx.tools.get(name,agent).execute(args,{agent});
    const loader='mcp__maimi__load_tools';
    await invoke(a,loader,{tools:['enterprise_tool_catalog','enterprise_skill_select','enterprise_tool_call']});
    assert.deepEqual(ctx.tools.getAll(b).map(x=>x.name),[loader]);
    const arg={connector:keys[0],action:'categories',arguments:{}};
    await assert.rejects(invoke(a,'enterprise_tool_call',arg));
    await invoke(a,'enterprise_skill_select',{plugins:[keys[0]]});
    await invoke(a,'enterprise_tool_call',arg);
    const materialQuery={connector:keys[0],action:'search_materials',arguments:{q:'ABC',q_mode:'prefix',sort:'m8_grade'}};
    const replacements={connector:keys[0],action:'search_replacements',arguments:{item_code:'X-1',direction:'out',page:2,page_size:10}};
    await invoke(a,'enterprise_tool_call',materialQuery);
    await invoke(a,'enterprise_tool_call',replacements);
    assert.deepEqual(calls,[arg,materialQuery,replacements]);
    allowed.delete(keys[0]);
    assert.deepEqual((await ctx.skills.list()).map(x=>x.name).sort(),keys.slice(1).sort());
    assert.equal(await ctx.skills.get(keys[0]),undefined);
    await assert.rejects(invoke(a,'enterprise_tool_call',arg));
  } finally {
    await ctx.fiber.dispose();
    await bridge.close();
    if(previous===undefined) delete process.env.MAIMI_LOCAL_MODEL_TOKEN;else process.env.MAIMI_LOCAL_MODEL_TOKEN=previous;
  }
});
