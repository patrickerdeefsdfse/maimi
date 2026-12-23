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
