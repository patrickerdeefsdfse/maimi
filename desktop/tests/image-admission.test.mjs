import test from 'node:test';
import assert from 'node:assert/strict';
import {companyModelDescription as normalize, nativeModelDescription as native} from '../shell/maimi/company-model-description.mjs';
import {createCompanyModelBridge} from '../shell/maimi/company-model-bridge.mjs';

const id='synthetic-legacy';
const image={type:'image_url',image_url:{url:'data:image/png;base64,aW1hZ2U='}};
const body={model:id,messages:[{role:'user',content:[{type:'text',text:'count'},image]}]};

test('legacy grants admit an image without claiming a verified capability',()=>{
  assert.deepEqual(normalize({id}),{id,name:id});
  assert.deepEqual(native(normalize({id})).input,['text','image']);
  for (const key of ['inputModalities','input_modalities']) {
    assert.deepEqual(native(normalize({id,[key]:['image','text']})).input,['text','image']);
    for (const modes of [null,[],['image'],['text'],['text','text','image'],['text','audio','image']])
      assert.deepEqual(native(normalize({id,[key]:modes})).input,['text']);
  }
  assert.deepEqual(native(normalize({id,input_modalities:['text'],inputModalities:['text','image']})).input,['text']);
});

async function fixture(t, snapshot, status=200) {
  const calls=[];
  const auth={owner:'fixture',generation:1,token:'local-fixture',expiresAt:Date.now()+60000};
  const bridge=await createCompanyModelBridge({
    getAuthorization:()=>({...auth,models:snapshot()}), testOnly:true, gatewayOrigin:'http://127.0.0.1:12345',
    fetchImpl:async (_url,init)=>{
      calls.push(JSON.parse(init.body));
      return Response.json(status===200?{choices:[{message:{content:'received'},finish_reason:'stop'}]}:
        {detail:'personal_model_image_rejected'},{status});
    },
  });
  t.after(()=>bridge.close());
  const send=async payload=>fetch(bridge.origin+'/v1/chat/completions',{
    method:'POST',headers:{authorization:'Bearer '+bridge.capability,'content-type':'application/json'},body:JSON.stringify(payload),
  });
  return {send,calls};
}

test('image from composer stays on the exact selected model without stripping, probes or replay',async t=>{
  const {send,calls}=await fixture(t,()=>[{id}]);
  assert.equal((await send(body)).status,200);
  assert.deepEqual(calls,[body]);
});
test('a text-only grant rejects the image locally but retains text chat',async t=>{
  const {send,calls}=await fixture(t,()=>[{id,inputModalities:['text']}]);
  assert.equal((await send(body)).status,422);
  assert.equal((await send({...body,stream:true})).status,422);
  assert.equal(calls.length,0);
  const text={model:id,messages:[{role:'user',content:'hello'}]};
  assert.equal((await send(text)).status,200);
  assert.deepEqual(calls,[text]);
});
test('a catalogue change while receiving an attachment stops the request',async t=>{
  let checks=0;
  const {send,calls}=await fixture(t,()=> ++checks===1?[{id}]:[]);
  assert.equal((await send(body)).status,403);
  assert.equal(calls.length,0);
});
test('a mutable catalogue cannot retroactively enable image input for an upload',async t=>{
  const shared={id,inputModalities:['text']};
  let checks=0;
  const {send,calls}=await fixture(t,()=>{
    if(++checks===2)shared.inputModalities.push('image');
    return [shared];
  });
  assert.equal((await send(body)).status,422);
  assert.equal(calls.length,0);
  assert.equal((await send(body)).status,200);
  assert.deepEqual(calls,[body]);
});
test('image-specific upstream rejection is shown once with no automatic text-only fallback',async t=>{
  const {send,calls}=await fixture(t,()=>[{id}],422);
  const response=await send(body);
  assert.equal(response.status,422);
  assert.match((await response.json()).error.message,/图片/);
  assert.deepEqual(calls,[body]);
});
