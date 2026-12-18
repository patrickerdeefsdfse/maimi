import assert from 'node:assert/strict';
import test from 'node:test';
import {Readable} from 'node:stream';
import {EW_KEYS,forwardEw} from '../shell/maimi/ew-bridge.mjs';
import {setup} from '../shell/maimi/ew-tools.mjs';

test('desktop forwards each exact EW ID through the same signed-in user session', async () => {
  const owner={owner:'fixture',token:'fixture',generation:1,expiresAt:Date.now()+60_000};
  const actions={
    'material-selection':'categories','material-alternatives':'search_replacements',
    'datasheet-assistant':'search_datasheets','bom-draft':'search_materials',
    'bom-optimization':'search_replacements','enterprise-knowledge':'list_repos',
    'knowledge-authoring':'list_write_targets','ew-case-search':'list_repos',
    'component-compare':'search_materials','technical-research':'list_repos',
  };
  assert.deepEqual(new Set(Object.keys(actions)), EW_KEYS);
  for (const [connector,action] of Object.entries(actions)) {
    const request={connector,action,arguments:{}};
    const req=Readable.from([Buffer.from(JSON.stringify(request))]);
    req.url='/v1/ew/invoke'; req.method='POST';
    const res={writeHead(status){ this.status=status; }, end(value){ this.body=JSON.parse(value); }};
    await forwardEw({req,res,owner,getAuthorization:()=>owner,gatewayOrigin:'https://company.example.invalid',
      signal:new AbortController().signal,fetchImpl:async(url,opt)=>{
        assert.equal(url,'https://company.example.invalid/v1/connectors/invoke');
        assert.equal(opt.headers.authorization,'Bearer fixture');
        const {request_id,...body}=JSON.parse(opt.body);
        assert.ok(request_id);
        assert.deepEqual(body,request);
        return Response.json({status:'completed',result:{connector}});
      }});
    assert.equal(res.status,200);
    assert.equal(res.body.result.connector,connector);
  }
});

test('desktop selections are limited to ready, explicitly granted skills in this conversation',async t=>{
  let tools;
  const base='http://127.0.0.1:31337/v1', agent={}, ctx={skills:{registerProvider(){}},effect(fn){fn();}};
  const reads=['material-alternatives','datasheet-assistant','enterprise-knowledge','technical-research'];
  const catalog=reads.map(plugin_key=>({plugin_key,status:'ready'}));
  catalog.push({plugin_key:'bom-draft',status:'not_configured'});
  t.mock.method(globalThis,'fetch',async(url,options)=>{
    assert.equal(url,base+'/ew/catalog');
    assert.equal(options.method,'GET');
    return Response.json({items:catalog});
  });
  const env=process.env;
  try {
    process.env={MAIMI_LOCAL_MODEL_TOKEN:'fixture'};
    setup(ctx,base,(_ctx,def)=>def,class {publish(defs){tools=defs;}});
  } finally { process.env=env; }
  const select=plugins=>tools.get('enterprise_skill_select').call({plugins},{agent});
  const lookup=async connector=>JSON.parse((await tools.get('enterprise_tool_catalog').call({connector},{agent})).content[0].text.split('\n')[0]).items;
  assert.deepEqual((await lookup(reads[0])).map(item=>item.plugin_key),[reads[0]]);
  assert.deepEqual(await lookup('knowledge-authoring'),[]);
  const invoke=(agent,connector)=>tools.get('enterprise_tool_call').call({connector,action:'list_repos',arguments:{}},{agent});
  await select(reads);
  await assert.rejects(select(['knowledge-authoring']),/未获/);
  await assert.rejects(select(['bom-draft']),/未就绪/);
  await assert.rejects(select([...reads,'bom-draft']),/四项/);
  await assert.rejects(select([reads[0],reads[0]]),/不同/);
  await assert.rejects(invoke({},'enterprise-knowledge'),/先选择/);
  await assert.rejects(invoke(agent,'knowledge-authoring'),/先选择/);
  catalog.pop(); catalog.pop();
  await assert.rejects(select(reads),/未获/);
  await select([]);
  await assert.rejects(invoke(agent,'enterprise-knowledge'),/先选择/);
});
