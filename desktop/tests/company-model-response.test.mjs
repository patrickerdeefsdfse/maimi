import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createCompanyModelBridge} from '../shell/maimi/company-model-bridge.mjs';

const frame = (delta, finish_reason = null) =>
  'data: ' + JSON.stringify({choices:[{index:0,delta,finish_reason}]}) + '\r\n\r\n';
const stop = frame({},'stop') + 'data: [DONE]\r\n\r\n';
const splitBytes = data => new Response(new ReadableStream({
  start(controller) {
    for (const b of Buffer.from(data)) controller.enqueue(Uint8Array.of(b));
    controller.close();
  }
}));

async function fixture(t) {
  const owner = {token:'fixture-only',owner:'synthetic',generation:1,expiresAt:Date.now()+60000,models:[{id:'test'}]};
  let reply, calls = 0;
  const bridge = await createCompanyModelBridge({
    gatewayOrigin:'http://127.0.0.1:9', testOnly:true, getAuthorization:()=>owner,
    fetchImpl:async () => { calls++; return reply; }
  });
  t.after(()=>bridge.close());
  return async (response, stream = true) => {
    reply = response;
    const before = calls;
    const result = await fetch(bridge.origin+'/v1/chat/completions',{
      method:'POST',headers:{authorization:'Bearer '+bridge.capability,'content-type':'application/json'},
      body:JSON.stringify({model:'test',stream,messages:[{role:'user',content:'测试'}]})
    });
    assert.equal(calls,before+1);
    return result;
  };
}

test('blank or reasoning-only SSE cannot finish successfully, including split CRLF and UTF-8', async t => {
  const ask = await fixture(t);
  for (const wire of [
    frame({content:'\t \r\n\u00a0\u200b\u2060\ufeff'})+stop,
    frame({reasoning_content:'中间信息'})+frame({content:'   '})+stop,
    frame({reasoning_content:'中间信息'})+'data: [DONE]\n\n',
    'data: {"choices":\ndata: [{"delta":{"content":" "},"finish_reason":"stop"}]}\n\n',
    frame({role:'assistant'})+stop
  ]) {
    const result = await ask(splitBytes(wire));
    const text = await result.text();
    assert.equal(result.status,200);
    assert.match(text,/"code":"EMPTY_RESPONSE"/);
    assert.match(text,/没有收到回答正文，请重试/);
    assert.doesNotMatch(text,/finish_reason":"stop|\[DONE\]/);
  }
});

test('valid tools, audio, text and non-stop terminations pass through unchanged', async t => {
  const ask = await fixture(t);
  for (const wire of [
    ': keepalive\n\n'+frame({content:' '})+frame({reasoning_content:'过程'})+frame({content:'你好🌱'})+stop,
    frame({content:'最后一条'},'stop')+'data: [DONE]\n\n',
    frame({tool_calls:[{function:{name:'lookup',arguments:'{}'}}]})+stop,
    frame({function_call:{name:'legacy'}})+stop,
    frame({audio:{data:'AA=='}})+stop,
    frame({content:'正文',refusal:'无法处理'})+stop,
    frame({},'length')+'data: [DONE]\n\n',
    frame({},'content_filter')+'data: [DONE]\n\n',
    'data: {"error":{"message":"test"}}\n\n'
  ]) assert.equal(await (await ask(splitBytes(wire))).text(),wire);
});

test('text arrays and refusals become displayable text, including after earlier text in the same stream',async t=>{
  const ask=await fixture(t);
  const prefix=': ping\r\n\r\n'+frame({content:'开头'});
  const wire=prefix+'id: 8\r\nevent: message\r\n'+frame({content:[
    {type:'text',text:'一🌱'},'二',{type:'refusal',refusal:'三'},{type:'thinking',text:'非正文'}
  ]})+frame({content:null,refusal:'拒答'})+stop;
  for(const response of [splitBytes(wire),new Response(wire)]){
    assert.equal(await (await ask(response)).text(),prefix+'id: 8\r\nevent: message\r\n'+
      frame({content:'一🌱二三'})+frame({content:'拒答',refusal:'拒答'})+stop);
  }
  for(const media of [{type:'image_url',image_url:{url:'fixture'}},{type:'audio',audio:'AA=='}]){
    for(const text of ['图片说明','']){
      const raw=await (await ask(splitBytes(frame({content:[media,{type:'text',text}]})+stop))).text();
      const packet=JSON.parse(raw.split('\r\n')[0].slice(6)).choices[0].delta;
      assert.equal(packet.content,text||'本次回复含有非文字内容，当前客户端无法直接显示。');
      assert.deepEqual(packet.content_parts,[media]);
    }
  }
  const result=await ask(Response.json({choices:[{message:{content:null,refusal:'说明'},finish_reason:'stop'}]}),false);
  assert.deepEqual((await result.json()).choices[0].message,{content:'说明',refusal:'说明'});
});

test('empty tool termination and unnamed tools cannot start a phantom tool step',async t=>{
  const ask=await fixture(t);
  for(const delta of [{},{tool_calls:[]},{tool_calls:[null]},{tool_calls:{}},{tool_calls:[{index:0,function:{arguments:'{}'}}]},
      {tool_calls:[{index:0,function:{name:'named'}},{index:1,function:{name:' '}}]}]){
    const raw=await (await ask(splitBytes(frame(delta)+frame({},'tool_calls')+'data: [DONE]\n\n'))).text();
    assert.match(raw,/EMPTY_RESPONSE/);
    assert.doesNotMatch(raw,/finish_reason":"tool_calls/);
    const json=await ask(Response.json({choices:[{message:delta,finish_reason:'tool_calls'}]}),false);
    assert.equal(json.status,502);
    assert.equal((await json.json()).error.code,'EMPTY_RESPONSE');
  }
  const wire=frame({tool_calls:[{index:0,id:'a',type:'function',function:{name:'lookup',arguments:'{'}}]})+
    frame({tool_calls:[{index:0,function:{arguments:'}'}}]})+frame({},'tool_calls')+'data: [DONE]\n\n';
  assert.equal(await (await ask(splitBytes(wire))).text(),wire);
});

test('local model permission failures explain recovery and never reach the provider', async t=>{
  const owner={token:'fixture-only',owner:'synthetic',generation:1,expiresAt:Date.now()+60000,models:[]};
  let calls=0;
  const bridge=await createCompanyModelBridge({
    gatewayOrigin:'http://127.0.0.1:9',testOnly:true,getAuthorization:()=>owner,
    fetchImpl:async()=>{calls++;throw new Error('unexpected upstream request');}
  });
  t.after(()=>bridge.close());
  for (const status of [403,401]){
    if(status===401)owner.expiresAt=0;
    const response=await fetch(bridge.origin+'/v1/chat/completions',{
      method:'POST',headers:{authorization:'Bearer '+bridge.capability,'content-type':'application/json'},
      body:JSON.stringify({model:'restricted-model',messages:[]})
    });
    assert.equal(response.status,status);
    const {error}=await response.json();
    assert.equal(error.code,status===403?'MODEL_NOT_AUTHORIZED':'COMPANY_SESSION_EXPIRED');
    assert.match(error.message,status===403?/模型.*权限/:/重新登录/);
    assert.equal(calls,0);
  }
});

test('common 4xx failures preserve status and expose only local Chinese advice', async t=>{
  const ask=await fixture(t);
  for(const [status,fragment] of [[400,'输入'],[401,'登录'],[403,'权限'],[404,'模型'],[408,'超时'],[415,'格式'],[422,'附件'],[451,'请求']]){
    const response=await ask(new Response('internal details',{status}));
    assert.equal(response.status,status);
    const {error}=await response.json();
    assert.ok(error.message.includes(fragment));
    assert.doesNotMatch(error.message,/internal/);
  }
});

test('reasoning is streamed before a final answer is available', {timeout:5000}, async t => {
  const ask = await fixture(t);
  let upstream;
  const thinking = frame({reasoning_content:'过程'});
  const result = await ask(new Response(new ReadableStream({start(controller) {
    upstream = controller;
    controller.enqueue(Buffer.from(thinking));
  }})));
  const reader = result.body.getReader();
  assert.equal(new TextDecoder().decode((await reader.read()).value),thinking);
  upstream.enqueue(Buffer.from(stop));
  upstream.close();
  assert.match(new TextDecoder().decode((await reader.read()).value),/EMPTY_RESPONSE/);
  assert.equal((await reader.read()).done,true);
});

test('JSON completions require visible content or a supported alternative', async t => {
  const ask = await fixture(t);
  for (const message of [
    {content:'  \n'}, {reasoning_content:'思考'}, {content:[{type:'text',text:'\u200b'}]},
    {content:[{type:'thinking',text:'中间信息'}]}
  ]) {
    const response = await ask(Response.json({choices:[{message,finish_reason:'stop'}]}),false);
    assert.equal(response.status,502);
    assert.equal((await response.json()).error.code,'EMPTY_RESPONSE');
  }
  for (const message of [
    {content:'成功'}, {content:[{type:'text',text:'回答'}]}, {content:[{type:'image',data:'AA=='}]},
    {content:null,tool_calls:[{function:{name:'lookup',arguments:'{}'}}]}
  ]) {
    const body = JSON.stringify({choices:[{message,finish_reason:'stop'}]});
    assert.equal(await (await ask(splitBytes(body),false)).text(),body);
  }
});

test('payload and rate failures include local advice without forwarding upstream details', async t => {
  const ask = await fixture(t);
  const tooLarge = await ask(new Response('private-detail',{status:413}));
  assert.equal(tooLarge.status,400);
  const {error} = await tooLarge.json();
  assert.equal(error.code,'PAYLOAD_TOO_LARGE');
  assert.match(error.message,/413.*缩小附件.*拆分输入/);
  for (const [headers,expected] of [
    [{'retry-after':'7'},'7'], [{'retry-after-ms':'1500'},'2'], [{'retry-after':'99999999'},null],
    [{'retry-after':'7 private-detail'},null], [{'retry-after':'0'},null], [{},null]
  ]) {
    const response = await ask(new Response('private-detail',{status:429,headers:{...headers,'x-extra':'private-detail'}}));
    assert.equal(response.status,429);
    assert.equal(response.headers.get('retry-after'),expected);
    assert.equal(response.headers.get('x-extra'),null);
    const body = await response.text();
    assert.doesNotMatch(body,/private-detail/);
    assert.match(body,expected ? new RegExp(expected+' 秒') : /稍后重试/);
  }
  const date = new Date(Date.now()+60000).toUTCString();
  const response = await ask(new Response('',{status:429,headers:{'retry-after':date}}));
  const delay = Number(response.headers.get('retry-after'));
  assert.ok(delay > 0 && delay <= 60);
});
