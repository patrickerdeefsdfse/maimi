import assert from 'node:assert/strict';
import test from 'node:test';
import { randomUUID } from 'node:crypto';
import { createToolkit } from '../dsh/toolkit/session-tools.mjs';
import { registerGuardedProvider } from '../personal-cloud/distributed-skills.mjs';

test('a single EW web grant confers only its own slash command and is rechecked while loading', async t => {
  const keys = ['material-selection','enterprise-knowledge','material-alternatives','datasheet-assistant',
    'bom-draft','bom-optimization','knowledge-authoring','ew-case-search','component-compare','technical-research'];
  const candidates = keys.map(name => ({name}));
  let skills = [], provider, withdraw = false;
  t.mock.method(globalThis,'fetch',async(url,opts)=>{
    assert.equal(url,'https://example.invalid/bundled');
    assert.equal(opts.headers.Authorization,'Bearer fixture');
    return Response.json({skills});
  });
  registerGuardedProvider({registerProvider(factory){provider=factory(new AbortController());}},
    ()=>({list:async()=>({candidates}),get:async row=>{ if (withdraw) skills=[]; return row; }}),
    {endpoint:'https://example.invalid',token:'fixture'});
  assert.deepEqual((await provider.list()).candidates,[]);
  for (const item of candidates) {
    skills = [item.name];
    withdraw = false;
    assert.deepEqual((await provider.list()).candidates,[item]);
    assert.equal(await provider.get(item),item);
    withdraw = true;
    await assert.rejects(provider.get(item),/UNAUTHORIZED/);
    await assert.rejects(provider.get(item),/UNAUTHORIZED/);
  }
});

test('cloud chat exposes gateway action schemas and preserves optional material search and replacement parameters', async () => {
  const plugin = 'material-selection';
  const actions = [
    {name:'search_materials',input_schema:{properties:{q_mode:{enum:['auto','exact','prefix','fuzzy']},sort:{type:'string'}}}},
    {name:'search_replacements',input_schema:{properties:{page:{type:'integer'},page_size:{type:'integer'}}}},
  ];
  const calls = [];
  const toolkit = createToolkit({remote:async (path,body) => {
    if (path === '/catalog') return {items:[{plugin_key:plugin,status:'ready',tools:actions}]};
    assert.equal(path,'/invoke');
    calls.push({action:body.action,arguments:body.arguments});
    return {status:'completed'};
  }});
  const session_id = randomUUID();
  const ctx = {clientKey:'employee-test',modelTaskAuthorized:true};
  const execute = args => toolkit.execute({session_id,...args},ctx);
  const requests = [
    {action:'search_materials',arguments:{q:'ABC',q_mode:'prefix',sort:'m8_grade'}},
    {action:'search_replacements',arguments:{item_code:'X-1',direction:'out',page:2,page_size:10}},
  ];
  try {
    assert.deepEqual((await execute({operation:'catalog'})).items[0].tools,actions);
    assert.deepEqual((await execute({operation:'catalog',connector:plugin})).items[0].tools,actions);
    assert.deepEqual((await execute({operation:'catalog',connector:'knowledge-authoring'})).items,[]);
    await assert.rejects(execute({operation:'catalog',connector:[]}),/CATALOG_FILTER_INVALID/);
    await execute({operation:'select',plugins:[plugin]});
    for (const request of requests) await execute({operation:'invoke',connector:plugin,...request});
    assert.deepEqual(calls,requests);
  } finally { await toolkit.close(); }
});
