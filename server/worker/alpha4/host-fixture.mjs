import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import http from 'node:http';
import net from 'node:net';
import {spawn} from 'node:child_process';
import {randomBytes,randomUUID,createHash} from 'node:crypto';
import {setTimeout as delay} from 'node:timers/promises';
const fixtureDefault=process.env.TEST_FLASH_REVISION==='1' ? 'deepseek-v4.1-flash-1214' : 'deepseek-v4.1-flash';
const simulated = http.createServer(async (req,res)=>{
 const uri=new URL(req.url,'http://localhost');
 if(uri.pathname.startsWith('/internal/storage/native/')){
   const reply=(status,data)=>{res.writeHead(status,{'content-type':'application/json'});res.end(JSON.stringify(data));};
   if(uri.pathname.endsWith('/resolve')){req.resume();reply(expireImage?410:404,{detail:expireImage?'expired':'not_found'});return;}
   if(uri.pathname.endsWith('/files')&&req.method==='POST'){
    let bytes=0;const h=createHash('sha256');
    for await(const part of req){bytes+=part.length;h.update(part);}
    const digest=h.digest('hex');
    assert.equal(digest,req.headers['x-maimi-sha256']);
    if(bytes===uploadData.length && digest===uploadSha)uploadObserved=true;
    else {assert.ok(bytes>20&&bytes<4096);imageObserved=true;}
    reply(201,{file_id:randomUUID(),bytes,sha256:digest,expires_at:new Date(Date.now()+3600000).toISOString()});return;
   }
   reply(404,{detail:'fixture_route_absent'});return;
 }
 if(uri.pathname.startsWith('/internal/native-workspace-state/')){
   const body=JSON.parse(await Array.fromAsync(req).then(c=>Buffer.concat(c).toString())||'{}');
   let reply={unit:'workspace',format_version:2,revision:String(rev),value:state};
   if(uri.pathname.endsWith('/write')){
     assert.equal(body.expected_revision,String(rev));state=body.value;rev++;
     if(replay)await replay.observe(state);
     reply={unit:'workspace',format_version:2,revision:String(rev),acknowledged:true,write_id:body.write_id};
   }
   res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify(reply));return;
 }
 if(uri.pathname.startsWith('/internal/native-history/')){
   const op=uri.pathname.split('/').at(-1), b=JSON.parse(await Array.fromAsync(req).then(c=>Buffer.concat(c).toString())||'{}');
   let item=history.get(b.id), reply;let status=200;
   if(op==='list'){reply={items:[...history.values()].map(v=>v.metadata),next:null};}
   else if(op==='create'){
     assert.equal(b.header.version,4);
     item={metadata:{header:b.header,eventCount:0,inheritedEventCount:b.inheritedEventCount||0,revision:'1'},events:[]};
     history.set(b.id,item);reply=item.metadata;
   }else if(!item){status=404;reply={detail:'history_not_found'};}
   else if(op==='read')reply={...item.metadata,events:item.events.slice(b.offset,b.offset+b.length)};
   else if(op==='append'){assert.equal(b.offset,item.events.length);item.events.push(...b.events);item.metadata.eventCount=item.events.length;item.metadata.revision=String(Number(item.metadata.revision)+1);reply=item.metadata;}
   else if(op==='admit')reply={admitted:true};
   else reply=item.metadata;
   res.writeHead(status,{'content-type':'application/json'});res.end(JSON.stringify(reply));return;
 }
 if(uri.pathname==='/internal/personal-cloud/model/v1/chat/completions'){
  const call=JSON.parse(Buffer.concat(await Array.fromAsync(req)).toString());assert.equal(call.model,fixtureDefault);
  if(activePreset){
   const names=(call.tools??[]).map(tool=>tool.function?.name??tool.name);
   const specs=JSON.stringify(call.tools??[]);
   const content=JSON.stringify(call.messages);
   const observation={names,patchListed:specs.includes('apply_patch'),bodyKeys:Object.keys(call),inPrompt:content.includes('apply_patch'),managerInPrompt:content.includes('plugin_manager'),inPromptRead:content.includes('read_image'),messageLengths:call.messages.map(m=>[m.role,JSON.stringify(m.content).length])};
   const prior=presetsObserved.get(activePreset);
   if(!prior||prior.names.length<=names.length)presetsObserved.set(activePreset,observation);
  }
  const reply={id:'synthetic-completion',created:1700000000,model:call.model};
  if(call.stream){
   res.writeHead(200,{'content-type':'text/event-stream'});
   for(const [delta,finish_reason] of [[{role:'assistant',content:'验收通过'},null],[{},'stop']]){
    res.write('data: '+JSON.stringify({...reply,object:'chat.completion.chunk',choices:[{index:0,delta,finish_reason}]})+'\n\n');
   }
   res.end('data: [DONE]\n\n');
  }else{
   res.writeHead(200,{'content-type':'application/json'});
   res.end(JSON.stringify({...reply,object:'chat.completion',choices:[{index:0,message:{role:'assistant',content:'验收通过'},finish_reason:'stop'}]}));
  }
  syntheticModelCalls++;return;
 }
 req.resume();
 if(uri.pathname==='/internal/personal-cloud/model/v1/session'){
   res.writeHead(200,{'content-type':'application/json'});res.end('{}');return;
 }
 if(uri.pathname.startsWith('/internal/personal-cloud/plugin-delivery/')||uri.pathname.startsWith('/internal/personal-cloud/connectors/')){
   res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({items:[],skills:[],plugins:[],tools:[]}));return;
 }
 console.log('FIXTURE_UNCONFIGURED_ENDPOINT',uri.pathname);
 res.writeHead(404,{'content-type':'application/json'});res.end('{}');
});
const replay=process.env.MAIMI_TEST_WORKSPACE_REPLAY
 ?await (await import('./workspace-replay.mjs')).prepare(process.env.MAIMI_TEST_WORKSPACE_REPLAY)
 :null;
let state=replay?.state??{},rev=replay?.rev??0;const history=replay?.history??new Map();
let activePreset;const presetsObserved=new Map();
const uploadData=process.env.MAIMI_TEST_LIFECYCLE==='1'?Buffer.alloc(12*1024*1024,78):Buffer.alloc(0);
const uploadSha=createHash('sha256').update(uploadData).digest('hex');let uploadObserved=false,imageObserved=false,expireImage=false,syntheticModelCalls=0;
await new Promise(r=>simulated.listen(8080,'127.0.0.1',r));
const token=randomBytes(32).toString('base64url');
const env={...process.env,CLOUD_ROUTE_TOKEN:token,CLOUD_MODEL_LEASE:'mcl_'+randomBytes(32).toString('base64url'),
 CLOUD_POD_UID:randomUUID(),CLOUD_OWNER_KEY:randomBytes(16).toString('hex'),CLOUD_WORKER_GENERATION:'1',
 MAIMI_WORKSPACE_STATE_BACKEND:'postgres',CLOUD_MODEL_BASE_URL:'http://localhost:8080/internal/personal-cloud/model/v1',
 CLOUD_MODEL_CATALOG_COUNT:'1',CLOUD_MODEL_CATALOG_0:JSON.stringify({
   data:[{id:'deepseek-v4.1-flash',name:'Test'},...(process.env.TEST_FLASH_REVISION==='1' ? [{id:fixtureDefault,name:'Test Flash revision'}] : [])],
   default_model:fixtureDefault})};
function launch(){
 const host=spawn(process.execPath,['/opt/personal-cloud/worker.mjs'],{env,stdio:['ignore','pipe','pipe']});
 host.on('error',e=>console.log('SPAWN_ERROR',e.name,e.code));
 for(const pipe of [host.stdout,host.stderr])pipe.on('data',b=>{
  const text=b.toString().replaceAll(token,'[synthetic]').replace(/\?token=[A-Za-z0-9_-]+/g,'?token=[synthetic]');
  process.stdout.write(text);
 });
 return host;
}
let child=launch();
async function live(){
 let ready;
 const until=performance.now()+75000;
 while(performance.now()<until){
  if(child.exitCode!==null)throw Error('ENTERPRISE_HOST_EXIT '+child.exitCode);
  try{const r=await fetch('http://127.0.0.1:3084/__cloud/ready',{headers:{Authorization:'Bearer '+token},signal:AbortSignal.timeout(1000)});
    if(r.ok){ready=await r.json();break;}
  }catch{}
  await delay(30);
 }
 assert.equal(ready?.status,'ready','enterprise startup');
 assert.equal(ready.path,'/workspace');
 assert.ok(rev>0, 'workspace revisions acknowledged');
}
const start=performance.now();
try{
 await live();
 console.log('ENTERPRISE_HTTP_READY_MS',Math.round(performance.now()-start));
 const home=await fetch('http://127.0.0.1:3084/',{headers:{Authorization:'Bearer '+token}});
 assert.equal(home.status,200);assert.match(await home.text(),/index[-.][\w-]+\.js/);
 assert.equal((await fetch('http://127.0.0.1:3084/__cloud/ready')).status,401);
 console.log('ENTERPRISE_HOST_FIXTURE_OK');
 if(process.env.MAIMI_TEST_LIFECYCLE==='1'){
  const headers={authorization:'Bearer '+token,'x-megmeet-client-lease':env.CLOUD_MODEL_LEASE,'content-type':'application/json'};
  const base='http://127.0.0.1:3084';
  const rpc=async (method,args)=>{
    const response=await fetch(base+'/api/'+method,{method:'POST',headers,body:JSON.stringify({type:'client-request',rpcId:randomUUID(),method,payload:{args}})});
    const body=await response.json();assert.equal(body.result?.ok,true,method+' '+response.status+' '+JSON.stringify(body));return body.result.value;
  };
  if(replay){
   await replay.run({rpc,child,history,read:()=>({state,rev,syntheticModelCalls})});
  }else{
  const created=await rpc('session/create',{request:{}});
  assert.ok(created.sessionId);console.log('SESSION_CREATE_OK');
  if(process.env.TEST_WEB_PRESETS==='1'){
   const roster=await rpc('agentPresets/list',{});
   assert.deepEqual(roster.presets.map(p=>p.id).sort(),['chat','cordis','minimal','standard']);
   await assert.rejects(rpc('session/create',{request:{agentPreset:'ptc'}}),/agent-preset\/not-found/);
   console.log('SUPPORTED_MODE_ROSTER_AND_API_OK');
   for(const preset of ['standard','minimal','cordis','chat']){
    activePreset=preset;
    const trial=await rpc('session/create',{request:{agentPreset:preset}});
    await rpc('session/prompt',{request:{sessionId:trial.sessionId,requestId:randomUUID(),mode:'queue',content:[{type:'text',text:'验收'}]}});
    for(let i=0;i<140;i++){
     if(presetsObserved.has(preset)&&JSON.stringify(history.get(trial.sessionId).events).includes('验收通过'))break;
     await delay(100);
    }
    assert.ok(presetsObserved.has(preset),'model tools for '+preset);
    console.log('MODEL_TOOLSET',preset,JSON.stringify(presetsObserved.get(preset)));
    if(process.env.TEST_FIXED==='1'){
     const observed=presetsObserved.get(preset);
     assert.ok(observed.names.length>0,preset+' model tools');
     assert.equal(observed.patchListed,false,preset+' sees incomplete patch tool');
     assert.ok(!observed.names.includes('plugin_manager'),preset+' sees cloud plugin manager');
     if(preset==='chat'){
      assert.ok(!['bash','read','edit','write','run_code'].some(name=>observed.names.includes(name)));
      assert.ok(observed.names.includes('web_search')&&observed.names.includes('web_fetch'));
     }
     if(preset==='standard'||preset==='cordis')assert.ok(observed.names.includes('edit')&&observed.names.includes('write'));
     assert.ok(!observed.names.includes('workflow')&&!observed.names.includes('run_code'));
    }
   }
   activePreset=undefined;syntheticModelCalls=0;
  }
  const up=await fetch(base+'/api/session/uploadFileBinary?'+new URLSearchParams({sessionId:created.sessionId,name:'sample.txt'}),{method:'POST',headers:{...headers,'content-type':'application/octet-stream'},body:uploadData});
  const receipt=await up.json();assert.equal(receipt.ok,true,JSON.stringify(receipt));assert.ok(uploadObserved);
  console.log('BINARY_UPLOAD_HASH_ROUNDTRIP_OK',uploadData.length);
  const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=', 'base64');
  const img=await fetch(base+'/api/session/uploadFileBinary?'+new URLSearchParams({sessionId:created.sessionId,name:'pixel.png',mediaType:'image/png'}),{method:'POST',headers:{...headers,'content-type':'application/octet-stream'},body:png});
  const imageAck=await img.json();assert.equal(imageAck.ok,true,JSON.stringify(imageAck));assert.ok(imageObserved);
  console.log('IMAGE_UPLOAD_HASH_ROUNDTRIP_OK');
  expireImage=true;
  await assert.rejects(rpc('session/attachment',{request:{sessionId:created.sessionId,attachment:imageAck.value.image}}),/session\/attachment[^\n]*"ok":false/);
  expireImage=false;console.log('EXPIRED_IMAGE_FAILED_WITHOUT_ENDING_SESSION');
  const message={sessionId:created.sessionId,requestId:randomUUID(),mode:'queue',content:[{type:'text',text:'验收'}]};
  await rpc('session/prompt',{request:message});
  for(let n=0;n<120;n++){
    if(syntheticModelCalls>0&&JSON.stringify(history.get(created.sessionId).events).includes('验收通过'))break;
    await delay(100);
  }
  const stored=history.get(created.sessionId);assert.ok(syntheticModelCalls>0,'simulated model called');
  assert.ok(JSON.stringify(stored.events).includes('验收通过'),'assistant text persisted');
  console.log('SESSION_MESSAGES_PERSISTED',stored.events.length);
  const fork=await rpc('session/fork',{request:{sessionId:created.sessionId}});
  assert.ok(fork.sessionId&&fork.sessionId!==created.sessionId);console.log('SESSION_FORK_OK');
  let legacySelected;
  if(process.env.TEST_WEB_PRESETS==='1'){
   legacySelected=await rpc('session/create',{request:{agentPreset:'standard'}});
   const switched=await rpc('session/create',{request:{sessionId:legacySelected.sessionId,agentPreset:'minimal'}});
   assert.equal(switched.sessionId,legacySelected.sessionId);
   assert.equal(switched.agentPreset,'minimal');
   await rpc('session/prompt',{request:{...message,requestId:randomUUID(),sessionId:legacySelected.sessionId}});
   for(let i=0;i<140&&!JSON.stringify(history.get(legacySelected.sessionId).events).includes('验收通过');i++)await delay(100);
  }
  const closed=new Promise(r=>child.once('exit',(code,signal)=>r({code,signal})));
  child.kill('SIGTERM');const exit=await closed;assert.equal(exit.code,0);
  if(legacySelected){
   const observed=history.get(legacySelected.sessionId);
   const events=observed.events.filter(e=>e.type==='agent-preset/selected');
   assert.equal(events.at(-1)?.data.agentPreset,'minimal');
   events.at(-1).data.agentPreset='ptc';
   assert.ok(!stored.events.some(e=>e.type==='agent-preset/selected'));
   stored.metadata.header.agentPreset='ptc';
   // These immutable histories represent the previous release. Any disk
   // checkpoint for them must likewise be the previous projection's version.
   let checkpoints=0;
   const ids=[created.sessionId,legacySelected.sessionId];
   for(const rel of await fs.readdir('/state/dsh',{recursive:true})){
    if(!rel.includes('session_projcache/')||!rel.endsWith('.json')||!ids.some(id=>rel.includes(id)))continue;
    const file='/state/dsh/'+rel;
    const disk=JSON.parse(await fs.readFile(file,'utf8'));
    const adjust=value=>{
     if(!value||typeof value!=='object')return;
     if(value.rows?.agentPreset&&value.rows.agentPreset.ver===2){
      value.rows.agentPreset.ver=1;value.rows.agentPreset.val='ptc';checkpoints++;return;
     }
     for(const nested of Object.values(value))adjust(nested);
    };
    adjust(disk);await fs.writeFile(file,JSON.stringify(disk));
   }
   assert.ok(checkpoints>=1,'old checkpoint fixture count '+checkpoints);
   console.log('LEGACY_PTC_VERSION_ONE_CHECKPOINTS',checkpoints);
   activePreset='restored-header';
  }
  const before=stored.events.length;child=launch();await live();
  const listed=await rpc('session/list',{_request:{}});
  assert.ok(JSON.stringify(listed).includes(created.sessionId));
  assert.ok(JSON.stringify(listed).includes(fork.sessionId));
  const resumed=await rpc('session/state',{request:{sessionId:created.sessionId}});
  assert.ok(Number.isSafeInteger(resumed.cursor));assert.equal(resumed.running,false);
  await rpc('session/prompt',{request:{...message,requestId:randomUUID()}});
  for(let n=0;n<120;n++){
   if(syntheticModelCalls>=2&&stored.events.slice(before).some(e=>JSON.stringify(e).includes('验收通过')))break;
   await delay(100);
  }
  assert.ok(syntheticModelCalls>=2&&stored.events.slice(before).some(e=>JSON.stringify(e).includes('验收通过')));
  if(legacySelected){
   const checkStandard=key=>{const names=presetsObserved.get(key)?.names??[];
    // The production adapter discovers enterprise skills on demand. The retired
    // office_document tool is absent. Verify the complete Standard roster after restore.
    assert.deepEqual([...names].sort(),[...presetsObserved.get('standard').names].sort());
    for(const n of ['read','write','edit','mcp__maimi__load_tools'])assert.ok(names.includes(n),key+' '+n);
    assert.ok(!names.includes('office_document'));
    assert.ok(!names.includes('run_code')&&!names.includes('workflow'));};
   checkStandard('restored-header');
   assert.equal(stored.metadata.header.agentPreset,'ptc');
   activePreset='restored-selection';
   const prior=history.get(legacySelected.sessionId).events.length;
   await rpc('session/prompt',{request:{...message,requestId:randomUUID(),sessionId:legacySelected.sessionId}});
   for(let i=0;i<140&&!history.get(legacySelected.sessionId).events.slice(prior).some(e=>JSON.stringify(e).includes('验收通过'));i++)await delay(100);
   checkStandard('restored-selection');
   assert.equal(history.get(legacySelected.sessionId).events.filter(e=>e.type==='agent-preset/selected').at(-1).data.agentPreset,'ptc');
   const childOfOld=await rpc('session/fork',{request:{sessionId:legacySelected.sessionId}});
   assert.ok(childOfOld.sessionId);
   console.log('LEGACY_PTC_HEADER_SELECTION_FORK_SAME_ID_AND_HISTORY_OK');
   activePreset=undefined;
  }
  await rpc('workspace/archiveSession',{request:{sessionId:fork.sessionId}});
  assert.ok(JSON.stringify(state).includes(fork.sessionId));
  await rpc('workspace/unarchiveSession',{request:{sessionId:fork.sessionId}});
  console.log('SESSION_CLOSE_REOPEN_LIST_RESUME_ARCHIVE_UNARCHIVE_OK');
  }
 }
 if(process.env.MAIMI_TEST_BROWSER==='1'){
  const frontend=http.createServer((req,res)=>{
    const path=new URL(req.url,'http://fixture').pathname;
    const state={mode:'cloud',client:'web',cloud:{name:'云端工作区',pinned:true,deletable:false,manual:false}};
    const stub={
       '/__megmeet/desktop/workspace':state,
       '/__megmeet/desktop/models/refresh':{notice:''},
       '/__megmeet/enterprise/plugins':{items:[]},
       '/__megmeet/enterprise/plugins/results':{items:[]},
       '/__megmeet/desktop/session':{...state,user:{employee_id:'M00000000',name:'验收'},expiresAt:Math.floor(Date.now()/1000)+7200},
       '/__megmeet/tools/catalog':{plugins:[],tools:[]},'/__megmeet/tools/state':{plugins:[],tools:[]}
    };
    if(Object.hasOwn(stub,path)){res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(stub[path]));return;}
    if(!req.url?.startsWith('/')||req.url.startsWith('//')||req.url.startsWith('/__')){res.writeHead(404);res.end();return;}
    const relay=http.request({hostname:'127.0.0.1',port:3084,method:req.method,path:req.url,headers:{...req.headers,host:'127.0.0.1:3084',authorization:'Bearer '+token,'x-megmeet-client-lease':env.CLOUD_MODEL_LEASE}},up=>{
      res.writeHead(up.statusCode,up.headers);up.pipe(res);res.on('close',()=>up.destroy());
    });
    relay.on('error',()=>{res.writeHead(502);res.end()});req.pipe(relay);
  });
  frontend.on('upgrade',(req,socket,head)=>{
    if(req.url.split('?')[0]!=='/api/remote.mux'){socket.end();return;}
    const relay=net.connect(3084,'127.0.0.1',()=>{
      const hdr={...req.headers,host:'127.0.0.1:3084',origin:'http://127.0.0.1:3084',authorization:'Bearer '+token,'x-megmeet-client-lease':env.CLOUD_MODEL_LEASE};
      relay.write('GET '+req.url+' HTTP/1.1\r\n'+Object.entries(hdr).map(([k,v])=>k+': '+v).join('\r\n')+'\r\n\r\n');
      if(head.length)relay.write(head);
      socket.pipe(relay).pipe(socket);
    });
    relay.on('error',()=>socket.destroy());socket.on('error',()=>relay.destroy());
    socket.on('close',()=>relay.destroy());relay.on('close',()=>socket.destroy());
  });
  await new Promise(r=>frontend.listen('/verify-browser/host.sock',r));
  console.log('LOCAL_BROWSER_FIXTURE_READY');
  await delay(190000);
  frontend.closeAllConnections();frontend.close();
 }
}finally{child.kill('SIGTERM');simulated.close();setTimeout(()=>process.exit(process.exitCode??0),2500).unref();}
