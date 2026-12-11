import assert from 'node:assert/strict';
import test from 'node:test';
import { randomUUID } from 'node:crypto';
import { createToolkit } from '../dsh/toolkit/session-tools.mjs';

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
    await execute({operation:'select',plugins:[plugin]});
    for (const request of requests) await execute({operation:'invoke',connector:plugin,...request});
    assert.deepEqual(calls,requests);
  } finally { await toolkit.close(); }
});
