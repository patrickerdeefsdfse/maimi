import assert from 'node:assert/strict';
import {test} from 'node:test';
import {companyModelDescription, nativeModelDescription} from '../shell/maimi/company-model-description.mjs';
import {createCompanyModelBridge} from '../shell/maimi/company-model-bridge.mjs';
import {sidebarRouteAllowed} from '../runtime/plugins/managed/runtime/policy.mjs';

test('a custom company model keeps its capabilities across the desktop boundary', () => {
  const row = {id:'second', name:'Second', contextWindow:96000, maxTokens:8192, inputModalities:['text','image'],
    reasoning:true, thinkingFormat:'deepseek', apiKey:'test-only', baseURL:'https://test.invalid'};
  const publicModel = companyModelDescription(row);
  assert.equal(publicModel.apiKey, undefined);
  assert.equal(publicModel.baseURL, undefined);
  assert.deepEqual(nativeModelDescription(publicModel), {id:'second', name:'Second', contextWindow:96000,
    maxTokens:8192, input:['text','image'], reasoning:true, compat:{thinkingFormat:'deepseek'}});
  assert.deepEqual(companyModelDescription({id:'old'}), {id:'old', name:'old'});
  assert.deepEqual(nativeModelDescription({id:'old'}), {id:'old', name:'old', input:['text','image']});
});

test('the desktop sidebar can start a side chat while unsafe previews remain blocked', () => {
  const path='/sidebar/api/sidechat.start';
  assert.equal(sidebarRouteAllowed(path,{surface:'desktop'}),true);
  assert.equal(sidebarRouteAllowed(path,{surface:'web'}),false);
  assert.equal(sidebarRouteAllowed('/sidebar/html?unsafe=1',{surface:'desktop'}),false);
});

test('Flash aliases and dated models keep the authorized ID and reasoning format', () => {
  for (const [id, name] of [
    ['deepseek-flash', 'Flash'],
    ['deepseek-v4.1-flash', 'V4.1 flash'],
    ['deepseek-v4.1-flash-1214', 'V4.1 flash 1214'],
    ['deepseek-v4.1-flash-261214', 'V4.1 flash 261214'],
    ['deepseek-v4.1-flash-20261214', 'V4.1 flash 20261214'],
  ]) {
    const model = companyModelDescription({id, reasoning:true, thinkingFormat:'deepseek', inputModalities:['text']});
    assert.deepEqual(nativeModelDescription(model), {
      id, name, reasoning:true, input:['text'], compat:{thinkingFormat:'deepseek'}
    });
  }
  assert.deepEqual(companyModelDescription({id:'custom', name:'DeepSeek V4.1 Flash 1214'}),
    {id:'custom', name:'V4.1 Flash 1214'});
});

test('the local model bridge forwards only authorized aliases and preserves thinking during streaming', async () => {
  const rows=['deepseek-flash','deepseek-v4.1-flash-261214','deepseek-v4.1-flash-20261214'];
  const auth={token:'local-fixture-only',owner:'synthetic',generation:1,expiresAt:Date.now()+30000,models:rows.map(id=>({id,reasoning:true,thinkingFormat:'deepseek'}))};
  const gatewayOrigin='http://127.0.0.1:12345';
  const accepted=[];
  const bridge=await createCompanyModelBridge({getAuthorization:()=>auth,gatewayOrigin,testOnly:true,fetchImpl:async(url,init)=>{
    assert.equal(url,gatewayOrigin+'/v1/personal-model/chat/completions');
    assert.equal(init.headers.authorization,'Bearer local-fixture-only');
    const data=JSON.parse(init.body);
    assert.equal(data.thinking.type,'enabled');
    assert.ok(rows.includes(data.model));
    accepted.push(data.model);
    return data.stream ? new Response('data: {"answer":"ok"}\n\ndata: [DONE]\n\n'):Response.json({answer:'ok'});
  }});
  try {
    const headers={Authorization:'Bearer '+bridge.capability,'Content-Type':'application/json'};
    const models=await (await fetch(bridge.origin+'/v1/models',{headers})).json();
    assert.deepEqual(models.data.map(x=>x.id),rows);
    const post=(model,stream=false)=>fetch(bridge.origin+'/v1/chat/completions',{headers,method:'POST',body:JSON.stringify({model,stream,thinking:{type:'enabled'},messages:[{role:'user',content:'hello'}]})});
    for (const id of rows){
      const answer=await post(id);
      assert.equal(answer.status,200);assert.equal((await answer.json()).answer,'ok');
      const streamed=await post(id,true);assert.equal(streamed.status,200);assert.match(await streamed.text(),/\[DONE\]/);
    }
    assert.equal((await post('not-authorized')).status,403);
    auth.models=[];
    assert.equal((await post(rows[0])).status,403);
    assert.equal(accepted.length,6);
  } finally {await bridge.close()}
});
