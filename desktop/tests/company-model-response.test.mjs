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

test('tools, multimodal data, refusals and non-stop terminations pass through unchanged', async t => {
  const ask = await fixture(t);
  for (const wire of [
    ': keepalive\n\n'+frame({content:' '})+frame({reasoning_content:'过程'})+frame({content:'你好🌱'})+stop,
    frame({content:'最后一条'},'stop')+'data: [DONE]\n\n',
    frame({tool_calls:[{function:{name:'lookup',arguments:'{}'}}]})+stop,
    frame({function_call:{name:'legacy'}})+stop,
    frame({content:[{type:'image_url',image_url:{url:'fixture'}}]})+stop,
    frame({audio:{data:'AA=='}})+stop,
    frame({refusal:'无法处理'})+stop,
    frame({},'length')+'data: [DONE]\n\n',
    frame({},'content_filter')+'data: [DONE]\n\n',
    'data: {"error":{"message":"test"}}\n\n'
  ]) assert.equal(await (await ask(splitBytes(wire))).text(),wire);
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
