import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {runInNewContext} from 'node:vm';

// Exercise both actual MCP call handlers without a DSH installation, employee
// credentials, a listening socket or any network traffic.
async function harness(desktop) {
  const url = new URL(desktop ? '../shell/maimi/ew-tools.mjs' :
    '../../server/worker/dsh/toolkit/adapter/index.mjs', import.meta.url);
  const source = await readFile(url, 'utf8');
  const body = source.slice(source.indexOf('export const name')).replace(/^export /gm, '')
    .replaceAll('import.meta.url', 'moduleURL');
  const connector = 'technical-research';
  const calls = [], released = [];
  let definitions, response;
  class Loader {publish(value) {definitions = value;}}
  const define = (_, item) => item;
  const ctx = {agents:{currentInitiator:()=>({})},skills:{registerProvider(){}},effect:fn=>fn()};
  const env = {
    URL, AbortSignal, moduleURL:url, EW_KEYS:new Set([connector]),
    fs:{readFileSync:()=> '---\nname: technical-research\ndescription: Synthetic\n---\nTest'},
    process:{env:{MAIMI_LOCAL_MODEL_TOKEN:'fixture-only'}},
    createMcpToolDefinition:define, McpToolLoader:Loader,
    captureToolScope:()=>({rootSessionId:'sample'}), acquireToolTicket:async()=> 'test-only-ticket',
    releaseToolTicket:async token=>released.push(token),
    fetch:async(_, request)=>{
      if (request.method==='GET') return Response.json({items:[{plugin_key:connector,status:'ready'}]});
      calls.push(JSON.parse(request.body));
      return Response.json(response);
    },
  };
  const exec = {agent:{}};
  if (desktop) {
    runInNewContext(body+'\nsetup',env)(ctx, 'http://127.0.0.1:9/v1', define, Loader);
    await definitions.get('enterprise_skill_select').call({plugins:[connector]}, exec);
  } else {
    runInNewContext(body+'\napply',env)(ctx, {endpoint:'http://127.0.0.1:9/__megmeet/tool-execute',token:'z'.repeat(32)});
  }
  return {calls, released, async catalog(value, args={}) {
    response = value;
    return definitions.get('enterprise_tool_catalog').call(args,exec);
  }, async invoke(value, args, action='search_kb') {
    response = value;
    return definitions.get('enterprise_tool_call').call({connector, action, arguments:args},exec);
  }};
}

test('cloud summarizes oversized catalogs without cutting schemas or changing the selection',async()=>{
  const {catalog, released}=await harness(false);
  const row={plugin_key:'technical-research',name:'Research',status:'ready',tools:[{name:'categories',input_schema:{description:'m'.repeat(90500)}}]};
  const full={items:[row],selected:['technical-research']};
  const result=JSON.parse((await catalog(full)).content[0].text.split('\n')[0]);
  assert.equal(result.summary_only,true);
  assert.deepEqual(result.selected,full.selected);
  assert.equal(result.items[0].plugin_key,row.plugin_key);
  assert.equal(result.items[0].tools,undefined);
  await assert.rejects(catalog(full,{connector:row.plugin_key}),/无法完整显示/);
  assert.equal(released.length,2);
});

for (const desktop of [true, false]) {
  const client = desktop ? 'desktop' : 'cloud';
  test(client+' keeps EW page, degradation and continuation intact and sends the next query unchanged',async()=>{
    const {invoke, calls, released} = await harness(desktop);
    const args = {code:'qa', keyword:'sample', page:3, page_size:50};
    const continuation = {result_offset:40, result_snapshot:'0'.repeat(24)};
    const first = {status:'completed',result:{degraded:true,warning:'检索已降级',continuation,
      items:Array.from({length:40},(_,i)=>({id:i, text:'🟢'.repeat(1050)}))}};
    const last = {status:'completed',result:{items:[{id:40,title:'完整末行'}]}};
    const read = async(value,params)=>{
      const {content} = await invoke(value,params);
      assert.deepEqual(JSON.parse(content[0].text.split('\n')[0]),value);
    };
    await read(first, args);
    await read(last, {...args, ...continuation});
    assert.deepEqual(calls.map(c=>c.arguments), [args, {...args,...continuation}]);
    if (!desktop) assert.equal(released.length,2);
  });

  test(client+' rejects oversized legacy EW replies rather than presenting cut JSON',async()=>{
    const {invoke, released} = await harness(desktop);
    const reply = {status:'completed',result:{items:[{description:'x'.repeat(90001)}]}};
    await assert.rejects(invoke(reply, {q:'sample'}, 'search_materials'), /无法完整显示/);
    await assert.rejects(invoke(reply, {}, 'list_write_targets'), /无法完整显示/);
    if (!desktop) assert.equal(released.length,2);
  });
}
