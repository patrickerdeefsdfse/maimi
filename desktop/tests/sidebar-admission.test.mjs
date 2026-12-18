import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {test} from 'node:test';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {pathToFileURL} from 'node:url';
const staged=process.env.MAIMI_TEST_INSTALLED_APP;
const source=new URL('../runtime/plugins/managed/runtime/policy.mjs',import.meta.url);
const counterpart=new URL('../shell/maimi/managed-plugin-source/policy.mjs',import.meta.url);
const policy=staged?pathToFileURL(join(staged,'dsh/plugins/managed/runtime/policy.mjs')):source;
const {sidebarFacade}=await import(policy);
function fixture(legacy={}) {
 const server={register(route){this.http=route;},registerUpgrade(route){this.upgrade=route;}};
 const ctx=sidebarFacade({webServer:server,connection:legacy},{surface:'desktop'});
 return {server,ctx};
}
const response=()=>Object.assign(new EventEmitter(),{writeHead(status){this.status=status;},end(){this.emit('finish');},destroy(){this.destroyed=true;this.emit('close');}});
const socket=()=>Object.assign(new EventEmitter(),{destroy(){this.destroyed=true;this.emit('close');}});
const request=()=>({url:'/sidebar/api/settings.get',destroy(){this.destroyed=true;}});
test('the RC.3 desktop sidebar policy is the same at both entry points',()=>{
 assert.deepEqual(readFileSync(source),readFileSync(counterpart));
 if(staged)assert.deepEqual(readFileSync(policy),readFileSync(join(staged,'maimi/managed-plugin-source/policy.mjs')));
});
test('the sidebar admits only the exact request while its required host peer is active',async()=>{
 const {server,ctx}=fixture();
 const req=request(),control=new AbortController();
 const reject=r=>ctx.connection.requestRejection(r);
 let calls=0;
 ctx.webServer.register({kind:'prefix',path:'/sidebar/api',handler:async r=>{
   calls++;
   assert.equal(reject(r),undefined);
   assert.ok(reject(request()));
   await Promise.resolve();
   assert.equal(reject(r),undefined);
   control.abort();
   assert.ok(reject(r));
 }});
 assert.equal(server.http.auth,'required');
 assert.ok(reject(req));
 for(const peer of [undefined,{},{signal:{aborted:false}},{signal:AbortSignal.abort()}]){
   const res=response();
   await server.http.handler(req,res,peer);
   assert.equal(res.status,403);
 }
 await server.http.handler(req,response(),control);
 assert.equal(calls,1);
 assert.ok(reject(req));
});
test('existing restrictions and legacy rejections survive the RC.3 adapter',async()=>{
 const {server,ctx}=fixture({requestRejection:()=> 'prior-denial'});
 assert.throws(()=>ctx.webServer.register({auth:'anonymous'}),/REQUIRES_AUTH/);
 assert.throws(()=>ctx.webServer.register({resource:{}}),/REQUIRES_HANDLER/);
 let calls=0;
 ctx.webServer.register({handler:req=>{
   calls++;
   assert.equal(ctx.connection.requestRejection(req),'prior-denial');
   throw Error('fixture error');
 }});
 const req=request();
 await assert.rejects(server.http.handler(req,response(),new AbortController()),/fixture error/);
 assert.ok(ctx.connection.requestRejection(req));
 for(const url of ['/sidebar/html?unsafe=1','/outside']){
   const res=response();await server.http.handler({url},res,new AbortController());
   assert.equal(res.status,403);
 }
 assert.equal(calls,1);
});
test('upgrade routes require the independently admitted fourth argument and close on peer revocation',async()=>{
 const {server,ctx}=fixture();
 const req={url:'/sidebar/ws/agent-opens'},peer=new AbortController();
 let calls=0;
 ctx.webServer.registerUpgrade({path:req.url,handler:r=>{calls++;assert.equal(ctx.connection.requestRejection(r),undefined);}});
 assert.equal(server.upgrade.auth,'required');
 const denied=socket();
 await server.upgrade.handler(req,denied,peer,undefined);
 assert.equal(denied.destroyed,true);
 const accepted=socket();
 await server.upgrade.handler(req,accepted,Buffer.alloc(0),peer);
 assert.equal(calls,1);assert.ok(ctx.connection.requestRejection(req));assert.ok(!accepted.destroyed);
 peer.abort();assert.equal(accepted.destroyed,true);
});

test('a streaming HTTP response stops on revocation and detaches on normal completion',async()=>{
 const {server,ctx}=fixture();
 ctx.webServer.register({handler:()=>{}});
 for(const ended of [false,true]){
   const control=new AbortController(),req=request(),res=response();
   await server.http.handler(req,res,control);
   assert.ok(ctx.connection.requestRejection(req));
   if(ended)res.end();
   control.abort();
   assert.equal(Boolean(req.destroyed),!ended);
   assert.equal(Boolean(res.destroyed),!ended);
   assert.equal(res.listenerCount('finish')+res.listenerCount('close'),0);
 }
});
