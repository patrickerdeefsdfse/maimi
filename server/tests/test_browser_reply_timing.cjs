// Offline Chromium test. Uses synthetic layout only, with all traffic intercepted.
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const source=name=>fs.readFileSync(path.join(__dirname,'../gateway/app',name),'utf8');

async function run(){
  const b=await chromium.launch({executablePath:process.env.CHROME_PATH,args:['--no-proxy-server']});
  try {
    const p=await b.newPage();
    const errors=[];
    p.on('pageerror',e=>errors.push(e.name));
    await p.route('**/*',r=>r.fulfill({contentType:'text/html',body:
      '<!doctype html><html><head><base href="/"></head><body><div data-composer-seat></div><div data-chat-flow></div></body></html>'}));
    await p.goto('https://example.invalid/maimi/web/chat');
    await p.addScriptTag({content:source('browser_editor_timing.js')});
    const report=await p.evaluate(async()=>{
      const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
      const begin=window.__MAIMI_BEGIN_VISIBLE_REPLY__,take=window.__MAIMI_TAKE_VISIBLE_REPLY_MS__;
      let turn=0;
      const flow=document.querySelector('[data-chat-flow]');
      function render(kind='response',hidden=false){
        const n=++turn;
        const user=document.createElement('div');
        user.dataset.chatTurn=String(n);user.dataset.chatFlowKind='user';
        const answer=document.createElement('div');
        answer.dataset.chatTurn=String(n);answer.dataset.chatFlowKind='assistant-step';answer.dataset.chatGroupPart=kind;
        const node=document.createElement('div');
        node.dataset.textInteractionSource='';
        node.textContent='synthetic';
        node.hidden=hidden;
        answer.append(node);
        flow.append(user,answer);
        return node;
      }
      render();
      begin()(true);
      await wait(180);
      const old=take();
      render('reasoning');
      await wait(180);
      const reasoning=take();
      const body=render('response',true);
      await wait(180);
      const hidden=take();
      const overlay=document.createElement('div');
      overlay.style.cssText='position:fixed;inset:0;z-index:100';
      document.body.append(overlay);
      body.hidden=false;
      await wait(180);
      const covered=take();
      overlay.remove();
      await wait(380);
      const visible=take(),duplicate=take();
      begin()(false);render();await wait(180);
      const failed=take();
      const first=begin(),second=begin();
      first(true);second?.(true);render();await wait(180);
      const overlap=take();
      begin()(true);
      Object.defineProperty(document,'hidden',{value:true,configurable:true});
      document.dispatchEvent(new Event('visibilitychange'));
      render();
      Object.defineProperty(document,'hidden',{value:false,configurable:true});
      document.dispatchEvent(new Event('visibilitychange'));
      await wait(180);
      return [old,reasoning,hidden,visible,covered,duplicate,failed,overlap,take()].map(ms=>ms??null);
    });
    assert.ok(Number.isInteger(report[3]) && report[3]>=500);
    assert.deepEqual(report.filter(ms=>ms!==null),[report[3]]);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({visible_once:true,excluded_prior_reasoning_background_overlay_failure_overlap:true}));
  }finally{await b.close();}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
