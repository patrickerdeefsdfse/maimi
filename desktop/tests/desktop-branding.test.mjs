import {test} from 'node:test';
import assert from 'node:assert/strict';
import {runInNewContext} from 'node:vm';
import {readFileSync,mkdtempSync,writeFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {serveWebDocument,forwardWebRequest} from '../shell/src/web-document.ts';
import {resolveDesktopLocale} from '../shell/src/locale.ts';
import {nativeModelDescription} from '../shell/maimi/company-model-description.mjs';

test('company UI occupies the three real branding slots and keeps employee titles untouched',()=>{
 let module,project;
 const slots=new Map();
 const title={textContent:'My DeepSeek Harness notes — DeepSeek Harness'};
 const document={head:{querySelector:selector=>selector==='title'?title:null}};
 const MutationObserver=class { constructor(listener){project=listener;} observe(){} disconnect(){} };
 const window={__ModuleLoader__:{load(record){module=record;}}};
 const source=readFileSync(new URL('../shell/maimi/native-desktop-ui/client.js',import.meta.url),'utf8');
 runInNewContext(source,{window,document,MutationObserver});
 const ui=module.factory(()=>({createElement:(name,props,...children)=>({name,props,children})}));
 ui.apply({slots:{inject:(_name,fn)=>fn(),register:({name,inject},render)=>slots.set(name,props=>render({...props,...inject?.()}))},
  effect:fn=>fn(),inject(_,run){run(this)},theme:{setTheme:id=>{preference=id}}});
 assert.deepEqual([...slots.keys()],['sidebar.brand.mark','sidebar.brand.name','conversation.hero.brand.mark','conversation.input.dock','conversation.input.overlay','sidebar.footer.action']);
 const mark=slots.get('sidebar.brand.mark')();
 assert.equal(mark.props.src,'/megmeet-wordmark.svg');
 assert.equal(mark.props.width,144);assert.equal(mark.props.height,14);
 assert.equal(slots.get('sidebar.brand.name')(),null);
 const hero=slots.get('conversation.hero.brand.mark')();
 assert.equal(hero.props['data-megmeet-home'],'');
 assert.match(hero.children[1].children[0],/^(上午好|下午好|晚上好)，今天想完成什么？$/);
 let preference='light';
 const dock=wide=>slots.get('sidebar.footer.action')({wide,useTheme:fn=>fn({preference})});
 for(const wide of [true,false]){
  const controls=dock(wide).children.filter(Boolean);
  assert.equal(controls.length,wide?2:1);
  assert.ok(controls.every(node=>node.name==='button'));
  assert.ok(!JSON.stringify(controls).includes('maimi-icon.png'));
 }
 for(const next of ['dark','system','light']){
  dock(true).children.at(-1).props.onClick();
  assert.equal(preference,next);
 }
 const css=readFileSync(new URL('../shell/renderer/maimi-light.css',import.meta.url),'utf8');
 assert.ok(css.includes('_previewBadge"] { display:none; }'));
 assert.equal(title.textContent,'My DeepSeek Harness notes — 麦格米特 MEGMEET');
 title.textContent='My DeepSeek Harness notes';project();assert.equal(title.textContent,'My DeepSeek Harness notes');
});

test('all desktop dictionaries and host HTML use corporate product naming without changing body text',async t=>{
 for(const locale of ['en','zh-CN','ja','es','fr','de','ru','pt']){
  const words=resolveDesktopLocale(locale).messages;
  assert.equal(words.aboutProduct,'麦格米特 MEGMEET');
  assert.ok(!JSON.stringify(words).includes('DeepSeek Harness'));
 }
 const dir=mkdtempSync(join(tmpdir(),'megmeet-ui-'));
 t.after(()=>rmSync(dir,{recursive:true,force:true}));
 writeFileSync(join(dir,'index.html'),'<html><head><title>DeepSeek Harness</title><link rel="icon" href="./favicon.svg" /></head><body>DeepSeek Harness</body></html>');
 const page=await (await serveWebDocument(new Request('dsh-app://app/'),dir)).text();
 assert.match(page,/<title>麦格米特 MEGMEET<\/title>/);
 assert.ok(page.includes('/maimi-icon.png') && page.includes('/maimi-light.css'));
 assert.ok(page.includes('/maimi-shell.css') && page.includes('/maimi-home.css'));
 assert.ok(!page.includes('favicon.svg'));
 assert.match(page,/<body>DeepSeek Harness<\/body>/);
});

test('model display names are short while compatibility, personal names and request IDs stay intact',()=>{
 const model=nativeModelDescription({id:'deepseek-v4-pro',name:'DeepSeek V4 Pro',thinkingFormat:'deepseek'});
 assert.equal(model.id,'deepseek-v4-pro');assert.equal(model.name,'V4 Pro');
 assert.equal(model.compat.thinkingFormat,'deepseek');
 assert.equal(nativeModelDescription({id:'deepseek-reasoner'}).name,'Reasoner');
 assert.equal(nativeModelDescription({id:'custom',name:'Private DeepSeek Notes'}).name,'Private DeepSeek Notes');
});

test('one stale connection retry is limited to static GET requests',async t=>{
 const real=globalThis.fetch;t.after(()=>{globalThis.fetch=real;});
 const fetchFile=(name,options)=>forwardWebRequest(new Request('dsh-app://app/'+name,options),'http://127.0.0.1:9/','fixture-only');
 let calls=0;
 const reset=()=>Object.assign(Error('reset'),{cause:{code:'ECONNRESET'}});
 globalThis.fetch=async()=>{if(++calls===1)throw reset();return new Response('loaded');};
 const response=await fetchFile('plugins/ui/client.js');
 assert.equal(calls,2);assert.equal(await response.text(),'loaded');
 assert.equal(response.headers.get('cache-control'),'no-store');
 globalThis.fetch=async()=>{calls++;throw reset();};
 for(const [name,options] of [['api/session',{}],['plugins/ui/client.js',{method:'POST'}],['plugins/ui/send',{}],['plugins/ui/client.js',{signal:AbortSignal.abort()}]]){
  calls=0;await assert.rejects(fetchFile(name,options),/reset/);assert.equal(calls,1);
 }
 calls=0;await assert.rejects(fetchFile('plugins/ui/client.js'),/reset/);assert.equal(calls,2);
 globalThis.fetch=async()=>{calls++;return new Response('offline',{status:503});};
 calls=0;assert.equal((await fetchFile('plugins/ui/client.js')).status,503);assert.equal(calls,1);
});
