import {lstatSync,readFileSync} from 'node:fs';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {isAbsolute,join} from 'node:path';
import {TOOLS,SERVER_NAME,SERVER_VERSION,createPilotCore,verifyPilotEngine} from './core/pilot-core.mjs';

export const name=SERVER_NAME;
export const inject=['skills','tools'];
const result=(text,failed=false)=>({content:[{type:'text',text}],isError:failed});
const denied=()=>result('DESKTOP_PILOT_NOT_GRANTED',true);

export async function apply(ctx,config={}){
  if(config.surface!=='desktop')throw Error('DESKTOP_PILOT_DESKTOP_ONLY');
  if(process.platform!=='win32'||process.arch!=='x64')throw Error('DESKTOP_PILOT_WINDOWS_X64_ONLY');
  if(config.grantMode!=='skill_grant'||!isAbsolute(config.runtimeRoot||''))throw Error('DESKTOP_PILOT_INVALID_POLICY');
  const {maimi,version}=JSON.parse(readFileSync(new URL('package.json',import.meta.url),'utf8'));
  if(version!==SERVER_VERSION||maimi.consentPolicy!=='local-task-v2'||
    ![maimi.engineSha256,maimi.grantSha256].every(x=>/^[0-9a-f]{64}$/.test(x)))throw Error('DESKTOP_PILOT_INVALID_RELEASE');
  const enginePath=fileURLToPath(new URL('bin/maimi-pilot-engine.exe',import.meta.url));
  // This bundled user guide is not a grant. No native process, tool catalog or
  // model-facing skill is activated by the mere presence of the guide.
  ctx.skills.register({name,description:'桌面操控助手 · 本机选定窗口后协助操作',provider:name,source:'runtime',
    invocation:{modelInvocable:false,userInvocable:true},
    content:readFileSync(new URL('SKILL.md',import.meta.url),'utf8')});
  let closed=false,epoch=0,loader,unpublish,core,owner,busy,loading;
  let stoppedAt=0,retiring,stopFailed=false,exitBy=0,resumed=false,verifiedStat=null;
  function verifyEngineCached(){
    const st=lstatSync(enginePath);
    if(!st.isFile())throw Error('PILOT_ENGINE_INTEGRITY');
    const key=`${st.dev}:${st.ino}:${st.size}:${st.mtimeMs}`;
    if(verifiedStat===key)return;
    verifyPilotEngine(enginePath,maimi.engineSha256);
    verifiedStat=key;
  }
  const pausedResult=()=>result('DESKTOP_PILOT_PAUSED，请等待本人继续，不得自动重试。',true);
  let paused=false,completed=0,last='idle',toolName='',boundCount=0,app='',deadline=0,alarm;
  const turnEnds=new WeakMap();
  const taskLimit=300_000;
  const headers={'Cache-Control':'no-store'};
  function clearTarget(){
    toolName=app='';
    deadline=boundCount=0;
    clearTimeout(alarm);
  }
  function watchTask(active){
    clearTimeout(alarm);
    deadline=performance.now()+taskLimit;
    alarm=setTimeout(()=>{if(core===active)stop('interrupted');},taskLimit);
    alarm.unref?.();
  }
  function record(tool,response,active){
    // A successful native call is one step, regardless of how many UI
    // actions it contained. No user text, screenshot or window title is kept.
    if(tool==='pilot_list_windows'){
      const {windows}=JSON.parse(response.content[0].text);
      if(!Array.isArray(windows)||windows.length<1||windows.length>3)throw Error('INVALID_SELECTION');
      boundCount=0;
      app='';
      watchTask(active);
    }
    if(tool==='pilot_bind_window'){
      const {bound_windows:windows}=JSON.parse(response.content[0].text);
      if(!Array.isArray(windows)||windows.length<1||windows.length>3)throw Error('INVALID_BIND');
      boundCount=windows.length;
      const exe=windows[0]?.process;
      app=typeof exe==='string'&&/^[\p{L}\p{N}_. ()+-]{1,44}\.exe$/iu.test(exe)?exe:'';
    }
    if(!['pilot_status','pilot_list_windows','pilot_bind_window'].includes(tool))++completed;
    last='done';
  }

  // A scope can end while the first async grant check is pending, before
  // it becomes the engine owner. Do not let stale definitions reacquire it.
  const disposedAgents=new WeakSet();
  function retiringEngine(){
    if(retiring&&!retiring.getReadiness().engine_running){
      retiring=undefined;
      stopFailed=false;
      exitBy=0;
    }
    // kill() may accept a request without delivering an exit event. Keep
    // blocking new tools, but let the employee retry from the local panel.
    if(retiring&&exitBy&&performance.now()>=exitBy)stopFailed=true;
    return retiring;
  }
  function stop(reason='interrupted'){
    if(core||busy||reason==='stopped')last=reason;
    clearTarget();
    // Invalidate requests still awaiting a grant before they can start the engine.
    ++stoppedAt;
    const previous=core||retiringEngine();
    core=owner=busy=undefined;
    retiring=previous;
    resumed=false;
    exitBy=previous?performance.now()+3000:0;
    try{stopFailed=previous?.shutdown()===false;}catch{stopFailed=true;}
    return !stopFailed;
  }
  function revoke(){
    ++epoch;
    stop();
    last='idle';
    completed=0;
    paused=false;
    const remove=unpublish;
    unpublish=undefined;
    remove?.();
  }
  async function granted(generation){
    if(closed||generation!==epoch)return false;
    try{
      const entry=await ctx.skills.get('company-'+name);
      return !closed&&generation===epoch&&entry?.provider==='maimi-company'&&entry.source==='runtime'&&
        entry.metadata?.version===version&&entry.metadata.sha256===maimi.grantSha256;
    }catch{return false;}
  }
  async function run(generation,tool,args,exec){
    const {agent,signal}=exec||{};
    if(disposedAgents.has(agent))return result('DESKTOP_PILOT_CANCELLED',true);
    if(tool==='pilot_stop'){
      if(closed||generation!==epoch)return denied();
      // The panel is the employee's global emergency stop. A model tool,
      // however, can only stop the task that belongs to its own session.
      if(!agent||signal?.aborted)return result('DESKTOP_PILOT_CANCELLED',true);
      if(owner&&owner!==agent)return result('DESKTOP_PILOT_BUSY',true);
      if(paused)return pausedResult();
      if(!stop('stopped'))return result('无法确认操控进程已退出，请退出麦米并核对。',true);
      return result(retiringEngine()?'已请求停止，正在等待操控进程退出。':'桌面操控已停止，窗口已释放。');
    }
    // A grant check may outlive a pause/resume cycle. Do not queue work
    // during a pause, and fence earlier checks at both transitions.
    if(closed||generation!==epoch)return denied();
    if(paused&&tool!=='pilot_status')return pausedResult();
    const startAt=stoppedAt,turn=turnEnds.get(agent);
    if(!await granted(generation)){
      if(generation===epoch)revoke();
      return denied();
    }
    if(startAt!==stoppedAt||turnEnds.get(agent)!==turn||!agent||disposedAgents.has(agent)||signal?.aborted)return result('DESKTOP_PILOT_CANCELLED',true);
    if(retiringEngine())return result('操控进程尚未退出，请先确认停止。',true);
    if(busy||(owner&&owner!==agent))return result('DESKTOP_PILOT_BUSY',true);
    if(tool==='pilot_status'&&!core)return result(JSON.stringify({engine_running:false,bound_windows:[]}));
    if(paused)return pausedResult();
    if(core&&(!core.getReadiness().engine_running||(deadline&&performance.now()>=deadline))){
      stop();
      return result('桌面操控已中断，请核对实际结果，勿自动重试。',true);
    }
    if(!core&&tool!=='pilot_list_windows')return result('WINDOW_SELECTION_REQUIRED，需要本人重新选择窗口。',true);
    if(!core){completed=0;resumed=false;}
    owner=agent;
    const active=core??=createPilotCore({enginePath,engineSha256:maimi.engineSha256,log:()=>{},
      authorized:async()=>await granted(generation)&&core===active&&!paused&&(!deadline||performance.now()<deadline)});
    const cancel=()=>{if(core===active)stop();};
    busy=active;
    toolName=tool;
    last='running';
    signal?.addEventListener('abort',cancel,{once:true});
    try{
      const response=await active.callTool(tool,args);
      if(!await granted(generation)||core!==active){cancel();return denied();}
      if(response.isError){
        const text=response.content?.[0]?.text||'';
        let errCode='';
        try{errCode=String(JSON.parse(text)?.error||'');}catch{}
        const recoverable=new Set([
          'STALE_UI_TREE','ELEMENT_NOT_FOUND','WINDOW_RECT_FAILED','WINDOW_MINIMIZED',
          'INVALID_BATCH_SIZE','INVALID_HOTKEY','TEXT_TOO_LONG','TARGET_OUTSIDE_BOUND_WINDOW',
          'TARGET_LOST_FOCUS','CONFIRMATION_REQUIRED',
        ]).has(errCode);
        if(recoverable){
          last='failed';
        }else{
          const interrupted=new Set(['USER_DENIED','USER_INTERRUPTED']).has(errCode)||
            /USER_(?:DENIED|INTERRUPTED)/.test(text);
          stop(interrupted?'interrupted':'failed');
        }
      }else record(tool,response,active);
      return response;
    }catch{
      cancel();
      return result(retiringEngine()?'已请求停止，请先确认操控进程退出。请勿自动重试。':
        '桌面操控已停止，请核对实际结果。请勿自动重试。',true);
    }finally{
      signal?.removeEventListener('abort',cancel);
      if(busy===active){
        busy=undefined;
        toolName='';
      }
    }
  }
  async function publish(generation){
    if(!await granted(generation)||retiringEngine())return;
    // Readiness verifies bytes and loader registration without launching a process.
    verifyPilotEngine(enginePath,maimi.engineSha256);
    const lib=join(config.runtimeRoot,'node_modules','@deepseek-ai','dsh-mcp-client','lib');
    const [{createMcpToolDefinition},{McpToolLoader}]=await Promise.all(
      ['index.js','types/tool-loading.js'].map(x=>import(pathToFileURL(join(lib,x)).href)));
    if(!await granted(generation)||unpublish)return;
    loader??=new McpToolLoader(ctx,name,96,{register:(scope,definition)=>scope.tools.register(definition)});
    unpublish=loader.publish(new Map(TOOLS.map(spec=>[spec.name,createMcpToolDefinition(ctx,{
      name:spec.name,rawName:spec.name,description:spec.description,inputSchema:spec.inputSchema,
      call:(args,exec)=>run(generation,spec.name,args,exec)
    })])));
  }
  function sync(enabled,accept){
    revoke();
    if(enabled&&!closed){
      const generation=epoch;
      loading=publish(generation).then(async()=>{
        if(!unpublish||!await granted(generation)){
          if(epoch===generation)revoke();
          return false;
        }
        return generation===epoch&&!closed&&!!unpublish;
      }).catch(()=>{if(epoch===generation)revoke();return false;});
      if(typeof accept==='function')accept(loading);
    }
  }
  ctx.on('maimi/pilot-access',sync);
  ctx.on('agent/turn-stopping',({agent})=>{
    if(!agent||typeof agent!=='object')return;
    turnEnds.set(agent,(turnEnds.get(agent)||0)+1);
    if(owner===agent)stop(busy?'interrupted':'done');
  });
  ctx.on('agent/disposed',({agent})=>{
    if(agent&&typeof agent==='object')disposedAgents.add(agent);
    if(owner===agent)stop();
  });
  ctx.effect(()=>()=>{closed=true;revoke();});

  async function snapshot(){
    await loading;
    const generation=epoch;
    let ready=!!unpublish&&await granted(generation);
    if(ready){
      try{verifyEngineCached();}catch{verifiedStat=null;ready=false;}
    }
    if(!ready&&generation===epoch&&unpublish)revoke();
    if(core&&((deadline&&performance.now()>=deadline)||(!busy&&!core.getReadiness().engine_running)))stop('interrupted');
    const stopping=!!retiringEngine();
    const remainingSeconds=deadline?Math.max(0,Math.ceil((deadline-performance.now())/1000)):0;
    return Response.json({name,version,ready:ready&&!stopping,stopping,stopFailed,paused,resumed,busy:!!busy,
      tool:toolName,completed,last,boundCount,app,remainingSeconds,
      engine_running:stopping||!!core?.getReadiness().engine_running},{headers});
  }
  async function control(request){
    // DSH dispatches registered routes only to the authenticated owner. The
    // desktop bridge validates its renderer and strips Origin on forwarding.
    const fail=status=>new Response(null,{status,headers});
    const read=key=>request.headers.get(key);
    if(request.method!=='POST'||read('X-Maimi-Pilot')!=='1'||
       !/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(read('Content-Type')||'')||
       (read('Origin')!==null&&read('Origin')!==new URL(request.url).origin)||
       (read('Sec-Fetch-Site')!==null&&read('Sec-Fetch-Site')!=='same-origin'))return fail(403);
    const generation=epoch,startAt=stoppedAt;
    if(Number(read('Content-Length'))>128)return fail(413);
    const body=await request.text().catch(()=>null);
    if(!body||body.length>128)return fail(400);
    let data;
    try{data=JSON.parse(body);}catch{return fail(400);}
    if(!data||Object.keys(data).length!==1||!['pause','resume','stop'].includes(data.action))return fail(400);
    if(closed||generation!==epoch)return fail(409);
    if(data.action==='stop'){
      // Stop is never queued behind a status poll, grant lookup or tool result.
      paused=false;
      stop('stopped');
    }else{
      if(startAt!==stoppedAt||request.signal?.aborted)return fail(409);
      if(data.action==='pause'){
        if(!paused){
          paused=true;
          stop('interrupted');
        }
      }else{
        if(retiringEngine())return fail(409);
        // No task, arguments or handles are replayed. The next task must
        // start with a fresh interactive selection from the local desktop.
        if(paused){
          ++stoppedAt;
          paused=false;
          resumed=true;
        }
      }
    }
    return snapshot();
  }
  ctx.inject(['connection'],scope=>{
    const connection=scope.get('connection');
    for(const [suffix,fetch] of [['readiness',snapshot],['control',control]]){
      scope.effect(()=>connection.fetch.register({
        path:'/api/maimi/plugins/desktop-pilot-'+suffix,methods:['POST'],requestBody:'buffered',fetch
      }));
    }
  });
  sync(true);
  await loading;
}
