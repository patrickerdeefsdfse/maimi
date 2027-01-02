// Exercise the real shell adapter without loading Electron, a browser, or any user profile.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readFileSync} from 'node:fs';
import {stripTypeScriptTypes,createRequire} from 'node:module';
import {join} from 'node:path';
import {runInNewContext} from 'node:vm';
import {EventEmitter} from 'node:events';
import {setImmediate as tick} from 'node:timers/promises';

const {GATEWAY}=createRequire(import.meta.url)('../shell/maimi/company-auth/deployment.cjs');
const code='ABCD-1234';
const source=readFileSync(new URL('../shell/src/company-shell-host.ts',import.meta.url),'utf8');
const script=stripTypeScriptTypes(source.replace(/^import .*$/gm,'').replace(/^export /gm,''),{mode:'transform'});
function fixture(launch,confirm=async()=>true){
  let browser,now=2000,starts=0;
  const Host=runInNewContext(script+'\nCompanyNativeDesktopHost',{
    app:Object.assign(new EventEmitter(),{getPath:()=>'.'}),shell:{openExternal:launch},safeStorage:{},join,
    AbortController,URL,Date:{now:()=>now},
  });
  const session={url:'fixture',desktopCookie:'fixture'};
  Host.loadAdapter=async()=>({
    async signInAndStartCompanyNativeSession(options){starts++;browser=options.openBrowser;return session;},
  });
  const host=new Host('.',()=>{},confirm);
  const flow=new AbortController();
  const details={verificationCode:code,expiresAt:5000,canReopen:true,signal:flow.signal};
  return {
    host,flow,details,get starts(){return starts;},expire(){now=5000;},
    async start(overrides={},invalid=false){
      await host.start();
      const path=invalid?'/wrong':'/v1/desktop/auth/authorize';
      return browser(GATEWAY+path,{...details,...overrides});
    },
  };
}

test('reopening carries only the current approved code, blocks overlapping clicks and expires in place',async()=>{
  let complete,opens=0;
  const page=fixture(async target=>{
    assert.ok(new URL(target).origin===GATEWAY);
    if(++opens===2)await new Promise(done=>{complete=done;});
  });
  assert.equal(await page.host.reopenBrowser(code),'ended');
  await page.start();
  assert.equal(augmentedState(page),true);
  assert.equal(await page.host.reopenBrowser('0000-0000'),'ended');
  const retry=page.host.reopenBrowser(code);
  assert.equal(await page.host.reopenBrowser(code),'busy');
  complete();
  assert.equal(await retry,'opened');
  page.expire();
  assert.equal(await page.host.reopenBrowser(code),'ended');
  assert.equal(page.host.browserState(code).canReopen,false);
  assert.equal(opens,2);
  assert.equal(page.starts,1);
  page.flow.abort();
  assert.equal(page.host.browserState(code),undefined);
});
function augmentedState(page){
  const view=page.host.browserState(code);
  assert.deepEqual(Object.keys(view).sort(),['canReopen','expiresAt','failed']);
  assert.equal(view.expiresAt,page.details.expiresAt);
  return view.canReopen;
}

test('invalid targets, declined confirmation, expiry while confirming and older gateways cannot be reused',async()=>{
  let launches=0;
  const launch=async()=>{launches++;};
  const invalid=fixture(launch);
  await assert.rejects(invalid.start({},true),/COMPANY_AUTH_URL_INVALID/);
  const declined=fixture(launch,async()=>false);
  await assert.rejects(declined.start(),/COMPANY_LOGIN_CANCELLED/);
  const late=fixture(launch,async()=>{late.expire();return true;});
  await assert.rejects(late.start(),/COMPANY_LOGIN_EXPIRED/);
  assert.equal(launches,0);
  const legacy=fixture(launch);
  await legacy.start({canReopen:false});
  for(const page of [invalid,declined,late,legacy])assert.equal(await page.host.reopenBrowser(code),'ended');
  assert.equal(launches,1);
});

test('launch failures are redacted and completion during a retry clears the opener',async()=>{
  let finish,attempts=0;
  const page=fixture(async()=>{
    if(++attempts===1)throw Error('do not expose fixture details');
    await new Promise(done=>{finish=done;});
  });
  await page.start();
  assert.equal(page.host.browserState(code).failed,true);
  assert.ok(augmentedState(page));
  const retry=page.host.reopenBrowser(code);
  await tick();
  page.flow.abort();
  finish();
  assert.equal(await retry,'ended');
  assert.equal(page.host.browserState(code),undefined);
  assert.equal(await page.host.reopenBrowser(code),'ended');
  assert.equal(attempts,2);
});

test('the IPC route requires the waiting top frame and the current answered confirmation',async()=>{
  const main=readFileSync(new URL('../shell/src/main.ts',import.meta.url),'utf8');
  const start=main.indexOf("ipcMain.handle('maimi:entry-action'");
  const end=main.indexOf('ipcMain.handle(DESKTOP_IPC.updatesChannelGet',start);
  assert.ok(start>0&&end>start);
  const frame={url:'dsh-app://shell/company-login.html?state=waiting'};
  const sender={mainFrame:frame},event={sender,senderFrame:frame};
  let invoke,opens=0;
  const context={
    ipcMain:{handle:(_,fn)=>{invoke=fn;}},COMPANY_CANDIDATE:true,URL,mainWindow:{webContents:sender},
    quitting:false,shuttingDown:false,companyLoginCode:code,answerCompanyLogin:()=>{},
    companyPreparation:undefined,workspaceStage:undefined,catalogPrompt:undefined,
    companyActiveHost:{reopenBrowser:()=>{opens++;return 'opened';},browserState:()=>undefined},
  };
  runInNewContext(stripTypeScriptTypes(main.slice(start,end)),context);
  const reopen=(input=code)=>invoke(event,'reopen-browser',input);
  assert.equal(await reopen(),'ended');
  context.answerCompanyLogin=undefined;
  await assert.rejects(invoke({...event,senderFrame:{...frame}},'reopen-browser',code),/ENTRY_FRAME_REQUIRED/);
  frame.url='dsh-app://app/';
  await assert.rejects(reopen(),/ENTRY_ORIGIN_REQUIRED/);
  frame.url='dsh-app://shell/company-login.html?state=expired';
  assert.equal(await reopen(),'ended');
  frame.url='dsh-app://shell/company-login.html?state=waiting';
  assert.equal(await reopen('0000-0000'),'ended');
  context.companyPreparation='models';
  assert.equal(await reopen(),'ended');
  context.companyPreparation=undefined;
  assert.equal(await reopen(),'opened');
  context.shuttingDown=true;
  assert.equal(await reopen(),'ended');
  assert.equal(opens,1);
});
