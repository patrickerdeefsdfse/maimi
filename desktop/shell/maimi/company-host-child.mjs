import path from 'node:path';
import {pathToFileURL} from 'node:url';
// Native desktop private IPC entry. Company credentials never enter this process.
import {startNativeCompanyHost} from './native-company-host.mjs';
import {installDesktopQuitInspection} from './upstream-native/quit-inspection.ts';
import {installDesktopUpdateTaskControl} from './upstream-native/update-tasks.ts';
import {serveDrag} from './company-file-drag.mjs';
import {localDragResource} from './upstream-native/file-drag.mjs';
import {createDistributedRuntime} from './distributed-runtime.mjs';
import {startupFailure} from './workspace-startup.mjs';
import {checkOrdinaryReader} from './wps-read/ordinary-reader.mjs';
let application,stopping;
const startup=new AbortController();
const cancelDrags=serveDrag(()=>application?.ctx,localDragResource);
let quitInspection,updateTasks,distribution;
const send=message=>new Promise(resolve=>process.connected?process.send(message,resolve):resolve());
const stop=()=>stopping??=(async()=>{
 startup.abort();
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
  const started=performance.now();
  const progress=stage=>{
   if(!startup.signal.aborted)void send({type:'startup-progress',stage,elapsedMs:Math.round(performance.now()-started)});
  };
  application=await startNativeCompanyHost(message,{progress,signal:startup.signal});
  if(stopping){await application.shutdown.shutdown(0);return;}
  progress('desktop');
  const {ctx}=application;
  distribution=createDistributedRuntime(ctx);
  quitInspection=installDesktopQuitInspection(ctx);
  updateTasks=installDesktopUpdateTaskControl(ctx);
  const baseUrl=ctx.webServer.protocol+'//127.0.0.1:'+ctx.webServer.port+'/';
  // Match the RC's private Desktop peer. The local launch secret is
  // process-scoped and never travels in a browser URL, log or profile.
  const secret=message.desktopSecret;
  if(typeof secret!=='string'||!/^[A-Za-z0-9_-]{43}$/.test(secret))throw Error('INVALID_DESKTOP_AUTH');
  const esm=path.join(message.runtimeRoot,'node_modules/@deepseek-ai/dsh-host-authentication-desktop/lib/index.js');
  const desktopAuth=await import(pathToFileURL(esm));
  if(stopping)return;
  await ctx.plugin(desktopAuth,{readSecret:()=>secret}).await();
  if(stopping)return;
  const admission=ctx.connection.authentication.authenticate({headers:{cookie:'dsh-desktop-session='+secret}});
  if('rejection' in admission)throw Error('DESKTOP_LOCAL_ENTRY_UNAVAILABLE');
  await send({type:'ready',url:baseUrl,injections:ctx.webServer.collectIndexInjections(admission.peer)});
 } catch (error) {
  if(stopping)return;
  await send({type:'fatal',message:'COMPANY_NATIVE_HOST_START_FAILED',reason:startupFailure(error)});process.exitCode=1;
  await stop();
 }
});
process.on('message',message=>{if(message?.type==='shutdown')void stop();});
process.on('message',async message=>{
 if(!Number.isSafeInteger(message?.requestId))return;
 try{
  if(message.type==='inspect-wps'){
   if(stopping||!application)throw Error();
   const {ctx}=application;
   const [skill,reader]=await Promise.all([
    ctx.skills.get('wps-read',{signal:AbortSignal.timeout(60_000)}),
    checkOrdinaryReader(ctx,process.env.DSH_PRIMARY_RUNTIME,startup.signal),
   ]);
   await send({type:message.type,requestId:message.requestId,available:skill?.provider==='maimi-wps',reader});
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
