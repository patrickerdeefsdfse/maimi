import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { TARGET } from './native-build.mjs';
import {managedPluginProfile} from './managed-plugin-source/profile.mjs';
import {installEwTools} from './ew-tools.mjs';
import * as wpsRead from './wps-read/skill.mjs';
import {prepareDesktopProfile} from './profile-state.mjs';
import {nativeModelDescription} from './company-model-description.mjs';

// The shell can be busy loading the first workspace while several keep-alive
// connections are idle. Give the client time to retire them after the advertised
// deadline. Never retry POST requests or extend request/authentication deadlines.
export function protectDesktopIdleSockets(server) {
  if (!server?.listening || typeof server.address !== 'function'
      || typeof server.keepAliveTimeoutBuffer !== 'number'
      || !server.keepAliveTimeout || server.address()?.address !== '127.0.0.1') return;
  server.keepAliveTimeoutBuffer = Math.max(server.keepAliveTimeoutBuffer, 12_000);
}

/** Start the real upstream Desktop profile through its public profile-boot API.
 * This integration candidate owns no client bundle and no cloud authorization. */
export async function startNativeCompanyHost({ runtimeRoot, profileRoot, home, historyRoot, modelBase, modelId, models=[{id:modelId}], primaryRuntime, packageManager,managedPlugins=true,managedPluginRoot }, {progress=()=>{}, signal}={}) {
  signal?.throwIfAborted();
  if(home!==undefined&&(home!==process.env.DSH_HOME||historyRoot!==path.join(home,'history-v3')))
    throw Error('DESKTOP_HISTORY_MIGRATION_INCOMPLETE');
  const base=new URL(modelBase);
  if(base.protocol!=='http:'||base.hostname!=='127.0.0.1'||!base.port||base.pathname!=='/v1'||base.search||base.hash||base.username||base.password)throw Error('LOOPBACK_MODEL_BRIDGE_REQUIRED');
  if(typeof modelId!=='string'||!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/.test(modelId))throw Error('MODEL_ID_INVALID');
  for(const name of ['dsh','dsh-app-boot','dsh-base','dsh-web-app']){
    const file=path.join(runtimeRoot,'node_modules/@deepseek-ai',name,'package.json');
    if(JSON.parse(fs.readFileSync(file,'utf8')).version!==TARGET.version)throw Error('NATIVE_RUNTIME_VERSION_MISMATCH');
  }
  const patch=[
    // Leave the existing account's skill roots unchanged. Neither credentials
    // nor executable skill files are ever copied into the history snapshot.
    ...(historyRoot?[
      {id:'storage-json',config:{root:path.join(historyRoot,'storages')}},
      {id:'attachment-local',config:{dshHome:historyRoot}},
    ]:[]),
    {id:'session-persistence-jsonl',disabled:true},
    {insert:[{id:'session-persistence-sqlite',name:'@deepseek-ai/dsh-session-persistence-sqlite',config:{root:path.join(historyRoot??process.env.DSH_HOME,'sessions'),recovery:'report'}}]},
    {id:'session-query-sqlite',config:{path:path.join(historyRoot??profileRoot,'session-search.sqlite'),openAt:'first-search'}},
    {id:'speech-to-text',config:{defaultProvider:'sensevoice-local',autoOrder:['sensevoice-local']}},
    {insert:[{id:'maimi-web-search',name:new URL('./company-search.mjs',import.meta.url).href,config:{endpoint:modelBase+'/web-search'}}]},
    {id:'web',config:{searchProvider:'maimi-company',fetchProvider:'http'}},
    {id:'system-prompt',disabled:true},
    {insert:[{id:'maimi-system-prompt',name:new URL('./company-system-prompt.mjs',import.meta.url).href,config:{personaPrefix:''}}]},
    {id:'llm-deepseek',disabled:true},{id:'llm-deepseek-account',disabled:true},
    // The upstream account notifications require accountUi from settings-account.
    // Enterprise sign-in replaces that pair. Leave all other notifications intact.
    {id:'ui-settings-account',disabled:true},{id:'ui-account-notifications',disabled:true},
    {id:'ui-brand-official',disabled:true},
    {insert:[{id:'maimi-desktop-identity',name:new URL('./native-desktop-ui/index.mjs',import.meta.url).href}]},
    {id:'authentication-token',disabled:true},
    {id:'session-log-deepseek',config:{enabled:false,maxBytes:8*1024*1024}},
    {id:'session-telemetry-otel',config:{mode:'DISABLED'}},
    {id:'desktop-product-telemetry',disabled:true},{id:'product-analytics',disabled:true},
    {insert:[{id:'maimi-company-llm',name:'@deepseek-ai/dsh-llm-pi-ai/provider',config:{
      provider:'maimi-company',displayName:'麦米公司模型',api:'openai-completions',baseURL:modelBase,
      apiKeyEnv:'MAIMI_LOCAL_MODEL_TOKEN',retryPolicy:{mode:'normal',maxRetries:0},models:models.map(nativeModelDescription),
      maxRequestImageBytes:12*1024*1024,
    }}]},
    {id:'agent-default-model',config:{provider:'maimi-company',model:modelId}},
    ...(managedPlugins?managedPluginProfile({surface:'desktop',runtimeRoot,pluginRoot:managedPluginRoot,workspaceRoot:profileRoot}):[]),
  ];
  const optionalBundles=['experimental-plugin-market-bundle','experimental-voice-input-bundle','read-aloud-bundle','session-auto-resume','office-frame-forwarding-bundle','experimental-terminal-bundle'].map(x=>'@deepseek-ai/dsh-'+x);
  prepareDesktopProfile({profileRoot,bundles:['@deepseek-ai/dsh-base','@deepseek-ai/dsh-web-app'],optionalBundles,retiredOptionalBundles:['@deepseek-ai/dsh-client-ui-environment','@deepseek-ai/dsh-cua-bundle'],patch});
  const load=p=>import(pathToFileURL(path.join(runtimeRoot,'node_modules/@deepseek-ai',p)).href);
  if (primaryRuntime !== undefined) {
    if (!path.isAbsolute(primaryRuntime) || !fs.statSync(primaryRuntime).isDirectory()) throw Error('NATIVE_PRIMARY_RUNTIME_REQUIRED');
    process.env.DSH_PRIMARY_RUNTIME=primaryRuntime;
  }
  signal?.throwIfAborted();
  progress('modules');
  const [{loadProfileDirectory,loadLayeredEnv},{runProfile}]=await Promise.all([
    load('dsh-app-boot/lib/index.js'),load('dsh/lib/profile-boot.js'),
  ]);
  signal?.throwIfAborted();
  progress('profile');
  const installAnchor=path.join(runtimeRoot,'node_modules/@deepseek-ai/dsh/package.json');
  const profile=loadProfileDirectory('dsh',profileRoot,installAnchor);
  signal?.throwIfAborted();
  progress('plugins');
  const application=await runProfile({environment:loadLayeredEnv('dsh',profileRoot),profile:'desktop',resolvedProfile:{profile,installAnchor},patchFiles:[],args:['--no-open','--host','127.0.0.1','--port','0'],...(packageManager===undefined?{}:{packageManager:{command:process.execPath,args:['--expose-internals',packageManager.pnpm],env:{ELECTRON_RUN_AS_NODE:'1',DSH_DESKTOP_NODE_EXECUTABLE:process.execPath,PATH:packageManager.nodeBin+path.delimiter+(process.env.PATH??'')}}})});
  try {
    signal?.throwIfAborted();
    progress('services');
    protectDesktopIdleSockets(application.ctx.webServer?.server);
    await installEwTools(application.ctx, runtimeRoot, modelBase);
    signal?.throwIfAborted();
    if (primaryRuntime !== undefined) {
      await application.ctx.plugin(wpsRead,{runtimeRoot,primaryRuntime,root:path.join(process.env.DSH_HOME,'dsh-runtimes','maimi-wps-read'),node:path.join(primaryRuntime,'dependencies','node','bin',process.platform==='win32'?'node.exe':'node')}).await();
    }
  } catch (error) { await application.shutdown.shutdown(signal?.aborted ? 0 : 1); throw error; }
  return application;
}
