// Native desktop private IPC entry. Company credentials never enter this process.
import {startNativeCompanyHost} from './native-company-host.mjs';
import {installDesktopQuitInspection} from './upstream-native/quit-inspection.ts';
import {installDesktopUpdateTaskControl} from './upstream-native/update-tasks.ts';
import {serveDrag} from './company-file-drag.mjs';
import {localDragResource} from './upstream-native/file-drag.mjs';
import {createDistributedRuntime} from './distributed-runtime.mjs';
let application,stopping;
const cancelDrags=serveDrag(()=>application?.ctx,localDragResource);
let quitInspection,updateTasks,distribution;
const send=message=>new Promise(resolve=>process.connected?process.send(message,resolve):resolve());
const stop=()=>stopping??=(async()=>{
 cancelDrags();
 await distribution?.close();
 await application?.shutdown.shutdown(0);await send({type:'shutdown-complete'});
 if(process.connected)process.disconnect();
})();
process.once('message',async message=>{
 try {
  if(message.type!=='maimi-native-start'||typeof message.capability!=='string')throw Error('PRIVATE_IPC_INIT_REQUIRED');
  process.env.DSH_HOME=message.home;
  // TOKEN deliberately matches the native subprocess credential scrub policy.
  process.env.MAIMI_LOCAL_MODEL_TOKEN=message.capability;
  application=await startNativeCompanyHost(message);
  if(stopping){await application.shutdown.shutdown(0);return;}
  const {ctx}=application;
  distribution=createDistributedRuntime(ctx);
  quitInspection=installDesktopQuitInspection(ctx);
  updateTasks=installDesktopUpdateTaskControl(ctx);
  const baseUrl=ctx.webServer.protocol+'//127.0.0.1:'+ctx.webServer.port+'/';
  const entries=[];
  ctx.emit(ctx.webServer,'webserver/entry-url',baseUrl,entries);
  const entry=entries.find(item=>{
    if(item.label!=='dsh web'||item.open!==true)return false;
    const url=new URL(item.url);
    return url.origin===new URL(baseUrl).origin&&url.pathname==='/'&&url.searchParams.has('token');
  });
  if(!entry)throw Error('DESKTOP_LOCAL_ENTRY_UNAVAILABLE');
  await send({type:'ready',url:entry.url,injections:ctx.webServer.collectIndexInjections(ctx.connection.browserPeer)});
 } catch {
  await send({type:'fatal',message:'COMPANY_NATIVE_HOST_START_FAILED'});process.exitCode=1;
  await stop();
 }
});
process.on('message',message=>{if(message?.type==='shutdown')void stop();});
process.on('message',async message=>{
 if(!Number.isSafeInteger(message?.requestId))return;
 try{
  if(message.type==='inspect-wps'){
   if(stopping||!application)throw Error();
   const skill=await application.ctx.skills.get('wps-read',{signal:AbortSignal.timeout(60_000)});
   await send({type:message.type,requestId:message.requestId,available:skill?.provider==='maimi-wps'});
  }
  if(message.type==='apply-distribution'){
   if(stopping||!distribution)throw Error();
   await distribution.execute(message.action);
   await send({type:message.type,requestId:message.requestId});
  }
  if(message.type==='quit-inspection'){
   if(stopping||!quitInspection)throw Error();
   await send({type:message.type,requestId:message.requestId,...await quitInspection()});
  }
  if(message.type==='update-tasks'&&['inspect','lock','unlock'].includes(message.action)){
   if(stopping||!updateTasks)throw Error();
   await send({type:message.type,requestId:message.requestId,active:await updateTasks(message.action)});
  }
 }catch{await send({type:message.type,requestId:message.requestId,active:true,activeTasks:true,scheduledTasks:true,error:'NATIVE_TASK_STATE_UNAVAILABLE'});}
});
process.once('disconnect',()=>{void stop();});
// The parent waits for handlers to exist before sending private startup data.
await send({type:'bootstrap-ready'});
