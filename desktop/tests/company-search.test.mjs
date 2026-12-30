import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createCompanyModelBridge} from '../shell/maimi/company-model-bridge.mjs';
import {apply} from '../shell/maimi/company-search.mjs';

test('company search explains invalid queries before making a request',async()=>{
 let provider;
 apply({web:{registerSearchProvider:p=>{provider=p;}}},{endpoint:'http://127.0.0.1:9/v1/web-search'});
 for(const query of ['  ',null,'一\n二','制表\t符','字'.repeat(401)]){
   await assert.rejects(provider.search({query}),/单行搜索关键词.*400/);
 }
});

test('employee search forwards only a bounded query through the company connector',async()=>{
 const auth={owner:'fixture',generation:1,token:'synthetic-company-credential',expiresAt:Date.now()+60000,models:[]};
 const calls=[];
 const bridge=await createCompanyModelBridge({gatewayOrigin:'http://127.0.0.1:9',testOnly:true,getAuthorization:()=>auth,
   fetchImpl:async(url,options)=>{
     calls.push({url,options});
     return Response.json({status:'completed',result:{sources:[],truncated:false}});
   }});
 try{
   const post=(body)=>fetch(bridge.origin+'/v1/web-search',{method:'POST',headers:{authorization:'Bearer '+bridge.capability,'content-type':'application/json'},body:JSON.stringify(body)});
   assert.equal((await post({query:'hello',url:'https://example.invalid'})).status,400);
   assert.equal((await post({query:'a'.repeat(401)})).status,400);
   assert.equal((await post({query:'hello'})).status,200);
   assert.equal(calls.length,1);
   const {url,options}=calls[0];
   assert.equal(url,'http://127.0.0.1:9/v1/connectors/invoke');
   assert.equal(options.headers.authorization,'Bearer '+auth.token);
   const body=JSON.parse(options.body);
   assert.deepEqual(body.arguments,{query:'hello',count:5});
   assert.equal(body.connector,'web-search');
   assert.equal(body.action,'web_search');
 }finally{await bridge.close();}
});

test('search errors give local instructions without changing cancellation or repeating the query',async t=>{
  let provider,reply,calls=0;
  apply({web:{registerSearchProvider:p=>{provider=p;}}},{endpoint:'http://127.0.0.1:9/v1/web-search'});
  t.mock.method(globalThis,'fetch',async()=>{calls++;return reply();});
  for(const [send,expected] of [
    [()=>new Response('fixture-only',{status:401}),/登录/],
    [()=>new Response('fixture-only',{status:429}),/频繁/],
    [()=>new Response('fixture-only',{status:503}),/搜索.*稍后/],
    [()=>Response.json({status:'failed'}),/搜索.*重试/],
    [()=>new Response('malformed'),/搜索.*重试/],
    [()=>{throw Error('fixture-only');},/搜索.*重试/],
  ]) {
    reply=send;
    const n=calls;
    await assert.rejects(provider.search({query:'合成输入'}),e=>expected.test(e.message)&&!e.message.includes('fixture-only'));
    assert.equal(calls,n+1);
  }
  const abort=new AbortController();
  reply=()=>{abort.abort();throw abort.signal.reason;};
  await assert.rejects(provider.search({query:'取消搜索'},abort.signal),{name:'AbortError'});
  reply=()=>Response.json({status:'completed',result:{sources:[],truncated:false}});
  assert.deepEqual(await provider.search({query:'正常搜索'}),{sources:[],truncated:false});
});
