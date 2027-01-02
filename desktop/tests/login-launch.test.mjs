import {test} from 'node:test';
import assert from 'node:assert/strict';
import {stripTypeScriptTypes} from 'node:module';
import {readFileSync} from 'node:fs';
import {EventEmitter} from 'node:events';
import {join} from 'node:path';
import {runInNewContext} from 'node:vm';
import {setImmediate as tick} from 'node:timers/promises';
import {beginDesktopLaunch} from '../shell/src/launch-timing.ts';

const src=name=>readFileSync(new URL('../shell/src/'+name+'.ts',import.meta.url),'utf8');
const moduleBody=name=>stripTypeScriptTypes(src(name).replace(/^import .*$/gm,'').replace(/^export /gm,''),{mode:'transform'});
const hostModule=moduleBody('company-shell-host');
const main=src('main');
function fixture(probe){
  const app=Object.assign(new EventEmitter(),{getPath:()=>'.'});
  const calls=[];
  const Host=runInNewContext(hostModule+'\nCompanyNativeDesktopHost',{app,join,AbortController,safeStorage:{}});
  Host.loadAdapter=async()=>({
    prepareCompanyGateway(signal){calls.push('probe');return probe(signal);},
    async signInAndStartCompanyNativeSession(options){
      calls.push('adopt');
      const result=await options.gatewayCheck;
      options.signal.throwIfAborted();
      calls.push(result);
      return {url:'fixture',desktopCookie:'fixture',stop:async()=>true};
    },
  });
  return {Host,app,calls,host:new Host('.',()=>{},async()=>true)};
}

test('anonymous gateway check overlaps the initial page only, without starting a session',async()=>{
  const ready=Promise.withResolvers();
  const {Host,app,calls,host}=fixture(()=>ready.promise);
  const check=Host.beginGatewayCheck();
  await tick();
  assert.deepEqual(calls,['probe']);
  ready.resolve(false);
  await tick();
  assert.equal(app.listenerCount('will-quit'),0);
  assert.deepEqual(calls,['probe']);
  await host.start(check);
  await host.start();
  assert.deepEqual(calls,['probe','adopt',false]);
  assert.ok(main.indexOf('startupCheck = firstCheck')<main.indexOf('try { await reconcileBackend()'));
  assert.match(main,/const check = startupCheck\s+startupCheck = undefined\s+const ready = await host\.start\(check\)/);
  assert.match(main,/await navigateMain\('dsh-app:\/\/shell\/company-login\.html\?state=waiting'\)[\s\S]+?await backend.start\(/);
});

test('a check that fails before page load is reported once, without browser fallback',async()=>{
  const failure=Object.assign(Error('login-tls'),{name:'CompanySignInError'});
  const {Host,app,calls,host}=fixture(async()=>{throw failure;});
  const check=Host.beginGatewayCheck();
  await tick();
  await assert.rejects(host.start(check),e=>e===failure);
  assert.deepEqual(calls,['probe','adopt']);
  assert.equal(app.listenerCount('will-quit'),0);
});

for(const reason of ['page failed','quit','stopped'])test('pending check is cancelled on '+reason,async()=>{
  const {Host,app,calls,host}=fixture(signal=>new Promise((_,reject)=>{
    signal.addEventListener('abort',()=>reject(signal.reason),{once:true});
  }));
  const check=Host.beginGatewayCheck();
  await tick();
  if(reason==='stopped'){
    const ended=assert.rejects(host.start(check),{name:'AbortError'});
    await tick();
    await host.stop();
    await ended;
  }else if(reason==='quit')app.emit('will-quit');
  else check.cancel();
  await assert.rejects(check.result,{name:'AbortError'});
  assert.equal(app.listenerCount('will-quit'),0);
  assert.deepEqual(calls,reason==='stopped'?['probe','adopt']:['probe']);
});

test('settings share one validated field, reloads and recovery still read disk',async()=>{
  let file={kind:'ready',fields:{channel:{kind:'valid',value:'stable'},allowTestAuthPopupWindow:{kind:'invalid',error:Error()}}};
  let reads=0;
  class DesktopSettingsFile{
    async read(){reads++;return file;}
    initialize(){return this.read();}
  }
  const {readDesktopSettings,DesktopUpdateSettings}=runInNewContext(
    moduleBody('settings')+'\n'+moduleBody('update-settings')+'\n;({readDesktopSettings,DesktopUpdateSettings})',
    {DesktopSettingsFile,console:{warn(){}}});
  const channel=new DesktopUpdateSettings('.','nightly');
  const settings=await readDesktopSettings('.');
  assert.equal(settings.updates.allowTestAuthPopupWindow,false);
  assert.equal(channel.resolveChannel(settings.initialChannel).channel,'stable');
  assert.equal(reads,1);
  file.fields={channel:{kind:'invalid',error:Error()},allowTestAuthPopupWindow:{kind:'valid',value:true}};
  const invalid=await readDesktopSettings('.');
  assert.equal(invalid.updates.allowTestAuthPopupWindow,true);
  assert.equal(channel.resolveChannel(invalid.initialChannel).kind,'error');
  file={kind:'error',error:Error()};
  assert.equal((await readDesktopSettings('.')).initialChannel,undefined);
  assert.equal((await channel.load()).kind,'error');
  file={kind:'missing'};
  assert.equal((await channel.load()).channel,'nightly');
  assert.equal(reads,5);
  assert.match(main,/desktopSettings.initialChannel\s+\? channelSettings.resolveChannel\(desktopSettings.initialChannel\)\s+: await channelSettings.load\(\)/);
});

test('environment check shows cumulative local timings once and stops on failure or document load',()=>{
  let now=50;
  const initial=beginDesktopLaunch(false,()=>now);
  assert.equal(initial.summary(),'');
  now=89.7;
  initial.mark('login');
  now=151;
  initial.mark('login');
  initial.mark('verified');
  initial.stop();
  initial.mark('profile');
  assert.equal(initial.summary(),'桌面启动（累计，含登录操作） · 登录页加载 40 ms · 身份确认 101 ms');
  const next=beginDesktopLaunch(true,()=>now);
  now=186;
  next.mark('document');
  next.mark('host');
  assert.equal(next.summary(),'重新进入（累计，含登录操作） · 主页面加载 35 ms');
});
