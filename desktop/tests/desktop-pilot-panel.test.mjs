import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {setImmediate as flush} from 'node:timers/promises';
import {forwardWebRequest} from '../shell/src/web-document.ts';

const source=readFileSync(new URL('../shell/maimi/native-desktop-ui/client.js',import.meta.url),'utf8');
const path='/api/maimi/plugins/desktop-pilot-';
const state={ready:true,engine_running:true,paused:false,stopping:false,busy:true,tool:'pilot_inspect_ui',
  completed:3,last:'running',app:'Excel',boundCount:1,remainingSeconds:183};
const text=node=>typeof node==='string'?node:node?.children?.map(text).join('')??'';
function fixture(){
  const calls=[],timers=new Set(),effects=[],refs=[];
  let module,entry,open=false,view={},i=0;
  const window={__ModuleLoader__:{load(record){module=record;}}};
  const document={head:{querySelector:()=>null}};
  const react={
    createElement:(type,props,...children)=>({type,props,children}),
    useState(initial){
      return typeof initial==='boolean'?[open,value=>{open=value;}]:[view,value=>{view=value;}];
    },
    useRef:current=>refs[i++]??={current},
    useEffect:fn=>effects.push(fn),
  };
  runInNewContext(source,{window,document,AbortController,
    setTimeout(fn,ms){const timer={fn,ms};timers.add(timer);return timer;},
    clearTimeout:timer=>timers.delete(timer),
    fetch(url,options){
      const response=Promise.withResolvers();
      calls.push({url,options,reply:value=>response.resolve(Response.json(value)),fail:()=>response.reject(Error('offline'))});
      return response.promise;
    },
  });
  const slots={inject:(_,attach)=>attach(),register({name,id},render){
    if(id==='maimi-desktop-pilot'){assert.equal(name,'sidebar.footer.action');entry=render;}
  }};
  module.factory(()=>react).apply({slots,inject(){}});
  const renderEntry=wide=>entry({wide});
  function dialog(){
    const node=renderEntry(true).children.at(-1);
    i=0;
    return node.type(node.props);
  }
  const trigger=renderEntry(true).children[1];
  assert.equal(trigger.props['aria-haspopup'],'dialog');
  assert.equal(text(trigger),'桌面操控');
  assert.equal(renderEntry(false).children[1].props['aria-label'],'桌面操控');
  assert.equal(calls.length,0);
  trigger.props.onClick();
  const node=dialog();
  let shown=false;
  node.props.ref.current={showModal(){shown=true;}};
  const cleanup=effects[0]();
  assert.equal(shown,true);
  const actions=()=>dialog().children.at(-1).children;
  return {calls,summary:()=>text(dialog()),actions,timers,
    close(){node.props.onClose();cleanup();assert.equal(open,false);},
    poll(){
      assert.equal(timers.size,1);
      const [timer]=timers;
      assert.ok([1200,3000].includes(timer.ms));
      timers.delete(timer);
      void timer.fn();
    }};
}

test('only an open desktop dialog polls and failed reads remove stale window information',async()=>{
  const ui=fixture();
  const [first]=ui.calls;
  assert.equal(first.url,path+'readiness');
  assert.equal(first.options.method,'POST');
  assert.equal(first.options.credentials,'same-origin');
  assert.equal(first.options.mode,'same-origin');
  assert.equal(first.options.redirect,'error');
  assert.equal(first.options.body,undefined);
  first.reply({...state,windowTitle:'Private',text:'Hidden'});
  await flush();
  assert.match(ui.summary(),/剩余 3:03.*读取界面控件.*已完成 3 步.*Excel/);
  assert.doesNotMatch(ui.summary(),/Private|Hidden/);
  ui.poll();ui.calls.at(-1).fail();
  await flush();
  assert.match(ui.summary(),/连接中断/);
  assert.doesNotMatch(ui.summary(),/Excel|读取界面控件|3:03/);
  assert.ok(ui.actions()[0].props.disabled);
  ui.poll();ui.calls.at(-1).reply({...state,ready:false});
  await flush();
  assert.match(ui.summary(),/本机未就绪/);
  assert.doesNotMatch(ui.summary(),/Excel|读取界面控件/);
  ui.poll();
  const waiting=ui.calls.at(-1);
  ui.close();
  assert.equal(waiting.options.signal.aborted,true);
  waiting.reply(state);
  await flush();
  assert.equal(ui.timers.size,0);
});

test('pause releases windows and resume only changes state, with no command replay',async()=>{
  const ui=fixture();
  ui.calls[0].reply(state);await flush();
  const [pause]=ui.actions();
  const request=pause.props.onClick();
  pause.props.onClick();
  assert.equal(ui.calls.length,2);
  ui.calls[1].reply({...state,engine_running:false,busy:false,paused:true,app:'',boundCount:0,remainingSeconds:0});
  await request;
  assert.match(ui.summary(),/已释放窗口.*重新选择窗口/);
  assert.equal(text(ui.actions()[0]),'继续');
  const resume=ui.actions()[0].props.onClick();
  ui.calls[2].reply({...state,engine_running:false,busy:false,app:'',boundCount:0,remainingSeconds:0,last:'idle'});
  await resume;
  assert.match(ui.summary(),/请在原对话中说“继续”/);
  assert.equal(ui.actions()[0].props.disabled,true);
  for(const [index,action] of ['pause','resume'].entries()){
    const {url,options}=ui.calls[index+1];
    assert.equal(url,path+'control');
    assert.equal(options.method,'POST');
    assert.equal(options.credentials,'same-origin');
    assert.equal(options.headers['X-Maimi-Pilot'],'1');
    assert.equal(options.headers['Content-Type'],'application/json');
    assert.deepEqual(JSON.parse(options.body),{action});
  }
  ui.poll();
  assert.equal(ui.calls.at(-1).url,path+'readiness');
  ui.close();
});

test('emergency stop supersedes a pending pause, ignores late replies and is never auto-retried',async()=>{
  const ui=fixture();
  ui.calls[0].reply(state);await flush();
  const pause=ui.actions()[0].props.onClick();
  const stop=ui.actions()[1].props.onClick();
  assert.equal(ui.calls[1].options.signal.aborted,true);
  assert.deepEqual(JSON.parse(ui.calls[2].options.body),{action:'stop'});
  ui.calls[2].fail();
  await stop;
  ui.calls[1].reply({...state,paused:true});
  await pause;
  assert.match(ui.summary(),/操作结果未确认/);
  assert.doesNotMatch(ui.summary(),/Excel|已暂停/);
  ui.poll();
  assert.equal(ui.calls[3].url,path+'readiness');
  ui.calls[3].reply({...state,stopping:true,ready:false});
  await flush();
  assert.match(ui.summary(),/正在停止/);
  assert.ok(ui.actions().every(item=>item.props.disabled));
  ui.close();
  assert.equal(ui.timers.size,0);
});

test('native forwarding keeps the control header and payload and rejects a foreign origin',async t=>{
  const endpoint='dsh-app://app'+path+'control';
  const host='http://127.0.0.1:9';
  const cookie='fixture=synthetic';
  const body=JSON.stringify({action:'stop'});
  const request=origin=>new Request(endpoint,{method:'POST',body,headers:{
    Origin:origin,'Content-Type':'application/json','X-Maimi-Pilot':'1',
  }});
  let calls=0;
  t.mock.method(globalThis,'fetch',async(url,init)=>{
    calls++;
    assert.equal(String(url),host+path+'control');
    assert.equal(init.method,'POST');
    assert.equal(init.headers.get('cookie'),cookie);
    assert.equal(init.headers.get('x-maimi-pilot'),'1');
    assert.equal(init.headers.get('content-type'),'application/json');
    assert.equal(await new Response(init.body).text(),body);
    return Response.json(state);
  });
  assert.equal((await forwardWebRequest(request('https://outside.invalid'),host,cookie)).status,403);
  assert.equal((await forwardWebRequest(new Request(endpoint,{method:'GET',headers:{'Sec-Fetch-Site':'cross-site'}}),host,cookie)).status,403);
  assert.equal((await forwardWebRequest(new Request(endpoint,{method:'GET',headers:{'Sec-Fetch-Site':'none'}}),host,cookie)).status,403);
  assert.equal((await forwardWebRequest(new Request(endpoint,{method:'GET',headers:{Origin:'null'}}),host,cookie)).status,403);
  assert.equal((await forwardWebRequest(new Request(endpoint,{method:'GET',headers:{Referer:'https://outside.invalid/page'}}),host,cookie)).status,403);
  assert.equal((await forwardWebRequest(new Request(endpoint,{method:'GET',headers:{Referer:'dsh-app://shell/login'}}),host,cookie)).status,403);
  const response=await forwardWebRequest(new Request(endpoint,{method:'POST',body,headers:{
    Origin:'dsh-app://app',Referer:'dsh-app://app/sessions/1','Sec-Fetch-Site':'same-origin','Content-Type':'application/json','X-Maimi-Pilot':'1',
  }}),host,cookie);
  assert.deepEqual(await response.json(),state);
  assert.equal(calls,1);
});

test('native forwarding permits safe non-API Sec-Fetch-Site: none and app Referer',async t=>{
  const host='http://127.0.0.1:9';
  const cookie='fixture=synthetic';
  let seenSite='';
  t.mock.method(globalThis,'fetch',async(_url,init)=>{
    seenSite=init.headers.get('sec-fetch-site')??'';
    return new Response('ok',{status:200});
  });
  const ok=await forwardWebRequest(new Request('dsh-app://app/plugins/test/bundle.js',{
    method:'GET',headers:{'Sec-Fetch-Site':'none'},
  }),host,cookie);
  assert.equal(ok.status,200);
  assert.equal(seenSite,'same-origin');
  assert.equal((await forwardWebRequest(new Request('dsh-app://app/plugins/test/bundle.js',{
    method:'POST',headers:{'Sec-Fetch-Site':'none'},
  }),host,cookie)).status,403);
});

test('a paused task stays released and a reopened panel distinguishes resume from its interrupted result',async()=>{
  const resumed={...state,busy:false,engine_running:false,completed:2,app:'',boundCount:0,
    remainingSeconds:0,last:'interrupted',resumed:true,stopFailed:false};
  const ui=fixture();
  ui.calls[0].reply({...resumed,paused:true,resumed:false});await flush();
  assert.match(ui.summary(),/已暂停.*已释放/);
  const resume=ui.actions()[0].props.onClick();
  ui.calls[1].reply(resumed);await resume;
  assert.match(ui.summary(),/等待重新选择窗口.*上轮已完成 2 步.*最近结果已中断.*不会自动执行/);
  assert.doesNotMatch(ui.summary(),/操作已中断/);
  ui.close();
  const reopened=fixture();
  reopened.calls[0].reply(resumed);await flush();
  assert.match(reopened.summary(),/等待重新选择窗口.*原对话中说“继续”/);
  assert.ok(reopened.actions().every(item=>item.props.disabled));
  reopened.poll();
  reopened.calls.at(-1).reply({...state,resumed:false,stopFailed:false,boundCount:2});
  await flush();
  assert.match(reopened.summary(),/2 个窗口（含 Excel）.*关闭面板不会停止操控/);
  assert.doesNotMatch(reopened.summary(),/重新选择窗口/);
  reopened.close();
  assert.ok(reopened.calls.every(call=>call.url===path+'readiness'));
});

test('an unconfirmed shutdown allows only a manual stop retry until exit is confirmed',async()=>{
  const ui=fixture();
  const failed={...state,ready:false,stopping:true,stopFailed:true,paused:false,busy:false,last:'stopped'};
  ui.calls[0].reply(failed);await flush();
  assert.match(ui.summary(),/停止未完成.*无法确认进程已退出.*请退出麦米并核对/);
  assert.doesNotMatch(ui.summary(),/已停止|已释放|Excel/);
  assert.ok(ui.actions()[0].props.disabled);
  assert.equal(ui.actions()[1].props.disabled,false);
  assert.equal(text(ui.actions()[1]),'重试停止');
  ui.poll();
  assert.equal(ui.calls[1].url,path+'readiness');
  ui.calls[1].reply(failed);await flush();
  const retry=ui.actions()[1].props.onClick();
  assert.ok(ui.actions().every(item=>item.props.disabled));
  assert.deepEqual(JSON.parse(ui.calls[2].options.body),{action:'stop'});
  ui.calls[2].reply({...failed,stopFailed:false});await retry;
  assert.match(ui.summary(),/正在停止/);
  assert.ok(ui.actions().every(item=>item.props.disabled));
  ui.poll();
  ui.calls[3].reply({...failed,stopFailed:false,stopping:false,ready:true,engine_running:false,
    remainingSeconds:0,boundCount:0,app:''});
  await flush();
  assert.match(ui.summary(),/已停止.*已释放/);
  assert.equal(ui.calls.filter(call=>call.url===path+'control').length,1);
  ui.close();
});
