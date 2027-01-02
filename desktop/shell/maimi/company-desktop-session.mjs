import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {fork} from 'node:child_process';
import {dragRequest} from './company-file-drag.mjs';
import {createRequire} from 'node:module';
import {createCompanyModelBridge} from './company-model-bridge.mjs';
import {companyModelDescription} from './company-model-description.mjs';
import {createCompanyDeviceLogin} from './company-device-login.mjs';
import {desktopSelfCheck} from './employee-self-check.mjs';
import {retireBundledReader} from './retire-bundled-reader.mjs';
import {startDesktopTelemetry} from './desktop-telemetry.mjs';
import {activeDesktopOutcomes} from './desktop-outcomes.mjs';
import {createDistributionSync} from './distributed-sync.mjs';
import {readAheadWorkspace} from './workspace-read-ahead.mjs';
import {prepareHistoryEpoch,historyIssue} from './history-epoch.mjs';
import {beginWorkspaceStartup,startupFailure,watchHostTermination} from './workspace-startup.mjs';
import nativeDigests from './trusted-native-digests.json' with {type:'json'};
const DESKTOP_VERSION='0.15.54';
const require=createRequire(import.meta.url);
const companyAuth=require('./company-auth/auth.cjs');
const MARKER='maimi-native-desktop-isolated-candidate-state-v1';
const accountKey=owner=>crypto.createHash('sha256').update('iam:'+owner).digest('hex').slice(0,32);
function stateDirectory(root){
 if(!path.isAbsolute(root))throw Error('ABSOLUTE_ISOLATED_STATE_REQUIRED');
 if(fs.existsSync(root)){
  if(fs.lstatSync(root).isSymbolicLink()||fs.readFileSync(path.join(root,'.maimi-candidate-state'),'utf8')!==MARKER)throw Error('STATE_IS_NOT_ISOLATED_CANDIDATE');
 }else{fs.mkdirSync(root,{recursive:true});fs.writeFileSync(path.join(root,'.maimi-candidate-state'),MARKER,{flag:'wx'});}
}
function validModels(models){return Array.isArray(models)&&models.length>0&&models.every(x=>typeof x?.id==='string'&&/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/.test(x.id));}
function ownedDirectory(root,...segments){
 let result=root;
 for(const segment of segments){result=path.join(result,segment);if(fs.existsSync(result)){const s=fs.lstatSync(result);if(s.isSymbolicLink()||!s.isDirectory())throw Error('LINKED_CANDIDATE_STATE');}else fs.mkdirSync(result);}
 return result;
}

/** Ready-message adapter for the official Electron HostProcess. Never returns a
 * company token, replaces a native UI bundle, or accesses an installed profile. */
export async function startCompanyNativeSession(options){
 const startup=beginWorkspaceStartup();
 try{
  const session=await openNativeSession(options,startup);
  startup.ready();
  return session;
 }catch(error){
  startup.fail(startupFailure(error));
  throw error;
 }
}
async function openNativeSession({auth,models,defaultModel,runtimeRoot,stateRoot,primaryRuntime,packageManager,gatewayOrigin='https://desktop-gateway.example.invalid',testOnly=false,onStatus=()=>{},onFailure=()=>{},onProfileReady,signal},startup){
 signal?.throwIfAborted();
 if(!auth||!/^M\d{8}$/.test(auth.user?.user_no)||typeof auth.token!=='string'||!auth.token||!(auth.expiresAt>Date.now())||!validModels(models))throw Error('VERIFIED_COMPANY_AUTH_REQUIRED');
 stateDirectory(stateRoot);
 const owner=auth.user.user_no;
 // The public skill provider and company receipt ledger belong to this account.
 // Only the versioned history backends get the separate storage location.
 const home=ownedDirectory(stateRoot,'accounts',accountKey(owner));
 retireBundledReader(home);
 const workspace=ownedDirectory(home,'workspace');
 const profileRoot=ownedDirectory(home,'native-profiles','desktop');
 const historyRoot=await prepareHistoryEpoch(home,signal).catch(error=>{
  signal?.throwIfAborted();
  throw entryError(historyIssue(error));
 });
 signal?.throwIfAborted();
 onProfileReady?.(profileRoot);
 let active=true,stopping,readyResolve,readyReject,reportedReady=false;
 let nextControl=1;const controls=new Map();
 const desktopSecret=crypto.randomBytes(32).toString('base64url');
 const session={owner,generation:1,token:auth.token,expiresAt:auth.expiresAt,models};
 let bridge,child,telemetry,distribution;
 try{
  bridge=await createCompanyModelBridge({getAuthorization:()=>active?{...session,expiresAt:auth.expiresAt}:null,gatewayOrigin,testOnly,...(testOnly?{}:{fetchImpl:companyAuth.gatewayFetch})});
  signal?.throwIfAborted();
  const env={};for(const key of ['PATH','Path','SystemRoot','TEMP','TMP','APPDATA','LOCALAPPDATA','USERPROFILE'])if(process.env[key])env[key]=process.env[key];
  // The Windows native loader supports standalone Node 24; keep Electron as the UI process.
  const windowsHost=process.platform==='win32' && Boolean(process.versions.electron);
  const executable=windowsHost
   ? fileURLToPath(new URL('../../runtime/primary-runtime/dependencies/node/bin/node.exe',import.meta.url))
   : process.execPath;
  if(!windowsHost && process.versions.electron)env.ELECTRON_RUN_AS_NODE='1';
  startup.stage('host');
  child=fork(new URL('./company-host-child.mjs',import.meta.url),[],{cwd:workspace,execPath:executable,execArgv:['--expose-internals'],env,silent:true});
 }catch(error){
  // No child/stop lifecycle exists yet. Reclaim every opened listener if bridge
  // creation, early cancellation or synchronous fork setup fails.
  await bridge?.close();
  active=false;session.generation++;
  throw error;
 }
 child.stdout.resume();
 child.stderr.on('data',startup.stderr);
 const ready=new Promise((resolve,reject)=>{readyResolve=resolve;readyReject=reject;});
 // The existing stop path must complete before the user can retry a slow host.
 const startupTimeout=setTimeout(()=>readyReject(entryError('workspace-timeout')),180_000);startupTimeout.unref();
 let shutdownComplete=false, reason;
 const {stopped,drain}=watchHostTermination(child,()=>{
  clearTimeout(startupTimeout);
  if(!reportedReady)readyReject(Error('NATIVE_HOST_EXITED'));
  else if(!shutdownComplete&&!stopping)onFailure(Error('NATIVE_HOST_EXITED'));
  void stop().catch(()=>{}); // The startup or backend owner awaits the same stop promise.
 });
 const stop=()=>stopping??=(async()=>{
  telemetry?.stop();
  await Promise.race([
   Promise.resolve(distribution?.stop()).catch(()=>{}),
   new Promise(resolve=>{const timer=setTimeout(resolve,3000);timer.unref();}),
  ]);
  clearTimeout(startupTimeout);signal?.removeEventListener('abort',aborted);
  for(const request of controls.values()){clearTimeout(request.timer);request.reject(Error('NATIVE_HOST_STOPPING'));}controls.clear();
  // Close admission and cancel outstanding enterprise work while the existing
  // IAM authorization can still retire its server-side connection grants.
  await bridge.close();
  active=false;session.generation++;
  if(child.connected)child.send({type:'shutdown'},()=>{});
  await Promise.race([stopped,new Promise(resolve=>{const timer=setTimeout(resolve,10000);timer.unref();})]);
  const forced=child.exitCode===null && child.signalCode===null;
  if(forced&&!child.killed)child.kill();
  await Promise.race([stopped,new Promise((_,reject)=>{const timer=setTimeout(()=>reject(Error('NATIVE_HOST_STOP_TIMEOUT')),5000);timer.unref();})]);
  onStatus('stopped');
  return shutdownComplete && !forced && child.exitCode===0 && child.signalCode===null;
 })();
 const aborted=()=>{readyReject(Error('DESKTOP_START_CANCELLED'));void stop().catch(()=>{});};
 signal?.addEventListener('abort',aborted,{once:true});
 child.on('error',error=>{
  if(!reportedReady&&!stopping){reason??=startupFailure(error);readyReject(Error('NATIVE_HOST_START_FAILED'));}
 });
 child.on('message',message=>{
  if(!reportedReady&&!stopping&&message?.type==='startup-progress'&&['modules','profile','plugins','services','desktop'].includes(message.stage)){
   startup.stage(message.stage);
   onStatus('workspace-'+message.stage);
  }
   if(message?.type==='bootstrap-ready'&&!stopping&&!reportedReady&&child.connected)child.send({type:'maimi-native-start',desktopSecret,home,historyRoot,profileRoot,runtimeRoot,primaryRuntime,packageManager,modelBase:bridge.origin+'/v1',models:models.map(companyModelDescription),modelId:models.find(x=>x.id===defaultModel)?.id ?? models[0].id,capability:bridge.capability},error=>{
   if(error&&!reportedReady&&!stopping)readyReject(Error('NATIVE_HOST_START_FAILED'));
  });
  if(message?.type==='fatal'&&!reportedReady&&!stopping){reason??=message.reason;readyReject(Error('NATIVE_HOST_START_FAILED'));}
  if(message?.type==='shutdown-complete')shutdownComplete=true;
  if(Number.isSafeInteger(message?.requestId)&&controls.has(message.requestId)){
   const request=controls.get(message.requestId);controls.delete(message.requestId);clearTimeout(request.timer);
   if(message.type!==request.type||message.error)request.reject(Error('NATIVE_TASK_STATE_UNAVAILABLE'));else request.resolve(message);
  }
  if(message?.type==='ready'&&!stopping&&!reportedReady){
   try{const url=new URL(message.url);if(url.protocol!=='http:'||url.hostname!=='127.0.0.1'||!url.port||url.username||url.password||url.pathname!=='/'||url.search||url.hash)throw Error();clearTimeout(startupTimeout);reportedReady=true;readyResolve({url:message.url,desktopCookie:'dsh-desktop-session='+desktopSecret,injections:message.injections});}
   catch{readyReject(Error('NATIVE_READY_URL_INVALID'));}
  }
 });
 const control=(type,action)=>new Promise((resolve,reject)=>{
  if(!active||!child.connected||stopping){reject(Error('NATIVE_HOST_NOT_ACTIVE'));return;}
  const requestId=nextControl++;
  const timeout=type==='apply-distribution'?30_000:2_000;
  const timer=setTimeout(()=>{controls.delete(requestId);reject(Error('NATIVE_CONTROL_TIMEOUT'));},timeout);timer.unref();
  controls.set(requestId,{resolve,reject,timer,type});child.send({type,requestId,...action===undefined?{}:{action}});
 });
 try{
  signal?.throwIfAborted();
  const page=await ready;
  signal?.throwIfAborted();
  if(stopping)throw Error('NATIVE_HOST_EXITED');
  if(auth.expiresAt<=Date.now())throw Object.assign(Error('expired'),{name:'CompanySignInError'});
  distribution=createDistributionSync({home,runtimeRoot,gatewayOrigin,testOnly,nativeDigests,
   ...(testOnly?{}:{fetchImpl:companyAuth.gatewayFetch}),
   getAuthorization:()=>active?auth:null,apply:action=>control('apply-distribution',action)});
  distribution.start();
  onStatus('ready');
  const outcomes=activeDesktopOutcomes();
  if(!testOnly)telemetry=startDesktopTelemetry({version:outcomes?.version ?? DESKTOP_VERSION,outcomes,getAuthorization:()=>active?auth:null,request:companyAuth.jsonRequest});
  return {...page,home,stop,resolveDragResource:(address,signal)=>dragRequest(child,address,signal),hasCompanySession:()=>active&&auth.expiresAt>Date.now(),refreshDistribution:()=>distribution.refresh(),
   selfCheck:()=>desktopSelfCheck({token:active?auth.token:undefined,workspace:active&&!stopping?workspace:undefined,gateway:gatewayOrigin,
    ...(testOnly?{}:{request:companyAuth.gatewayFetch})}),
   inspectQuit:async()=>{const v=await control('quit-inspection');if(typeof v.activeTasks!=='boolean'||typeof v.scheduledTasks!=='boolean')throw Error('NATIVE_CONTROL_INVALID');return {activeTasks:v.activeTasks,scheduledTasks:v.scheduledTasks};},
   updateTasks:async action=>{if(!['inspect','lock','unlock'].includes(action))throw Error('NATIVE_UPDATE_ACTION_INVALID');const v=await control('update-tasks',action);if(typeof v.active!=='boolean')throw Error('NATIVE_CONTROL_INVALID');return v.active;},cloudEntryRequired:false,companyPublishAllowed:false};
 }
 catch(error){
  // Never reopen the workspace while an earlier Host still owns the profile.
  try{await stop();}finally{
   if(!reportedReady&&!signal?.aborted)await drain();
   startup.fail(reason??startupFailure(error));
  }
  if(!reportedReady&&!signal?.aborted&&['NATIVE_HOST_START_FAILED','NATIVE_HOST_EXITED','NATIVE_READY_URL_INVALID'].includes(error?.message)){
   throw entryError('workspace-failed');
  }
  throw error;
 }
 finally{child.stderr.off('data',startup.stderr);child.stderr.resume();}
}

function entryError(reason, failure){
 const error=Object.assign(Error(reason),{name:'CompanySignInError'});
 if(Number.isInteger(failure?.status)&&failure.status>=400&&failure.status<=599)error.status=failure.status;
 if(typeof failure?.trace==='string'&&/^[a-f0-9]{32}$/.test(failure.trace))error.trace=failure.trace;
 return error;
}

// Keep the verified identity inside the main process while waiting for a user
// decision. No host, workspace or model access is created from a failed list.
async function discoverModels(deviceLogin,{openBrowser,signal,onStatus=()=>{},onAuthenticated,onCatalogProblem}){
 let auth;
 for(;;){
  signal?.throwIfAborted();
  if(!auth)auth=await deviceLogin.authenticate({openBrowser,signal,onStatus});
  signal?.throwIfAborted();
  if(!(auth.expiresAt>Date.now()))throw entryError('expired');
  onAuthenticated?.();
  let problem='unavailable';
  try{
   const {value}=await companyAuth.jsonRequest('/v1/personal-model/models',{token:auth.token,signal});
   signal?.throwIfAborted();
   if(!(auth.expiresAt>Date.now()))throw entryError('expired');
   if(validModels(value?.data)){
    return {auth,models:value.data.map(companyModelDescription),defaultModel:value.default_model};
   }
   if(Array.isArray(value?.data)&&!value.data.length)problem='empty';
  }catch(error){
   signal?.throwIfAborted();
   if(error?.status===401||!(auth.expiresAt>Date.now()))throw entryError('expired');
   if(error?.status===403)problem='denied';
  }
  if(!onCatalogProblem)throw entryError('models-'+problem);
  const action=await onCatalogProblem(problem,auth.expiresAt);
  signal?.throwIfAborted();
  if(action==='expired')throw entryError('expired');
  if(action==='switch-account'){
   // Persist the no-resume decision and queue revocation before a fresh login.
   // A storage failure must stop the switch rather than resume the old user.
   await deviceLogin.signOut(auth);
   auth=undefined;
  }else if(action!=='retry-models')throw entryError('cancelled');
 }
}

// Main-process only. No state directory, stored proof or model list is
// opened here. The validated transport remains owned by companyAuth.
export function prepareCompanyGateway(signal){
 return companyAuth.prepareGateway(signal);
}

/** Reuse the existing PKCE/verification-code IAM flow unchanged. Synthetic tests
 * inject neither a production URL override nor company credentials into native. */
export async function signInAndStartCompanyNativeSession(options){
 const {openBrowser,signal}=options;
 if(typeof openBrowser!=='function')throw Error('SYSTEM_BROWSER_CALLBACK_REQUIRED');
 signal?.throwIfAborted();stateDirectory(options.stateRoot);
 // Scope capability discovery to this sign-in; never cache an account or
 // carry an anonymous answer into a restarted desktop host.
 const loginApi={...companyAuth};
 const deviceLogin=createCompanyDeviceLogin({directory:ownedDirectory(options.stateRoot,'device-auth'),safeStorage:options.safeStorage,api:loginApi});
 let session;
 const expiry=companyAuth.createSessionExpiry({onExpire:()=>{options.onFailure?.(Error('COMPANY_SESSION_EXPIRED'));},renew:companyAuth.renewSession});
 const readAhead=new AbortController();
 if(process.platform==='win32')void readAheadWorkspace(options.runtimeRoot,
  signal?AbortSignal.any([signal,readAhead.signal]):readAhead.signal);
 try{
  let discovery;
  try {
    const remembered=await (options.gatewayCheck ?? prepareCompanyGateway(signal));
    signal?.throwIfAborted();
    if(typeof remembered==='boolean')loginApi.capabilities=async()=>remembered;
    discovery=await discoverModels(deviceLogin,options);
  } catch (error) {
    if(error?.name==='CompanySignInError')throw error;
    throw entryError(error?.message==='COMPANY_LOGIN_CANCELLED'||signal?.aborted?'cancelled':
     error?.message==='COMPANY_LOGIN_EXPIRED'?'expired':companyAuth.loginProblem(error),error);
  }
  const {auth}=discovery;
  if(!(auth.expiresAt>Date.now()))throw entryError('expired');
  session=await startCompanyNativeSession({...options,...discovery,gatewayOrigin:companyAuth.GATEWAY,testOnly:false,
   onStatus(stage){
    if(stage==='workspace-services')readAhead.abort();
    options.onStatus?.(stage);
   }});
  expiry.arm(auth);const stop=session.stop;
  session.stop=async()=>{expiry.clear();await deviceLogin.stop();return stop();};
  session.blockResume=async()=>{deviceLogin.blockResume();};
  session.signOut=async()=>{expiry.clear();deviceLogin.blockResume();await stop();try{return await deviceLogin.signOut(auth);}finally{await deviceLogin.stop();}};
  session.deviceStatus=()=>deviceLogin.status();
  return session;
 }catch(error){expiry.clear();await deviceLogin.stop();await session?.stop();throw error;}
 finally{readAhead.abort();}
}
