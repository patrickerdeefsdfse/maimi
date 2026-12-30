import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

const read=name=>readFileSync(new URL('../shell/'+name,import.meta.url),'utf8');
const source=read('maimi/native-desktop-ui/client.js');
function fixture(){
 const state={files:0,failures:0,waiting:0,refused:false,sending:false,interruptible:false};
 const label={textContent:'',dataset:{}};
 const rail={
  querySelector:()=>state.refused,
  querySelectorAll(selector){
   if(selector.includes('_item'))return {length:state.files};
   if(selector.includes('_thumbnailFailed'))return {length:state.failures};
   if(selector.includes('_progressTrack'))return {length:state.waiting};
   throw new Error('Unexpected attachment query');
  },
 };
 const card={
  querySelector(selector){
   if(selector.includes('_rail'))return state.files?rail:null;
   if(selector.includes('data-sending'))return state.sending;
   if(selector.includes('停止生成'))return state.interruptible;
   return null;
  },
 };
 const seat={querySelector:()=>label,querySelectorAll:()=>[]};
 const root={closest:name=>name==='[data-composer-seat]'?seat:name==='[data-composer-card]'?card:{}};
 const jobs=[],slots={};
 let listener,disconnected=false,mod;
 class MutationObserver{
  constructor(fn){listener=fn}
  observe(el,options){assert.equal(el,seat);assert.ok(options.attributeFilter.includes('disabled'))}
  disconnect(){disconnected=true}
 }
 const react={
  createElement:(name,props)=>({name,props}),
  useRef:()=>({current:root}),
  useEffect:fn=>jobs.push(fn),
 };
 const window={__ModuleLoader__:{load:value=>{mod=value}}};
 const document={head:{querySelector:()=>null}};
 runInNewContext(source,{MutationObserver,window,document});
 mod.factory(()=>react).apply({inject(){},slots:{
  inject:(name,fn)=>fn(),register:({id},fn)=>{slots[id]=fn},
 }});
 const {props}=slots['maimi-composer-status']();
 assert.equal(props.role,'status');
 assert.equal(props['aria-atomic'],true);
 slots['maimi-seasons']();
 const cleanup=jobs[0]();
 function update(changes,insideEditor=false){
  Object.assign(state,changes);
  listener([{target:{closest:selector=>insideEditor&&selector.includes('[contenteditable]')}}]);
  return label.textContent;
 }
 return {update,label,close(){cleanup();assert.equal(disconnected,true)}};
}

test('draft feedback handles pending, failed, non-retryable and removed attachments without reading their names',()=>{
 const f=fixture();
 assert.equal(f.update({files:3,waiting:2}),'正在准备附件，剩余 2 个');
 assert.match(f.update({failures:1}),/1 个附件添加失败.*重试或移除/);
 assert.doesNotMatch(f.update({refused:true}),/重试/);
 assert.equal(f.update({files:2,waiting:0,failures:0}),'已添加 2 个附件');
 assert.equal(f.update({files:0}),'');
 f.close();
});
test('submit and running cues disappear with their native controls and ignore editing mutations',()=>{
 const f=fixture();
 assert.equal(f.update({sending:true},true),'');
 assert.equal(f.update({}),'正在发送，请稍候');
 assert.match(f.update({sending:false,interruptible:true}),/任务进行中/);
 assert.equal(f.update({interruptible:false}),'');
 f.close();
});
test('trajectory feedback preserves virtual rows, error data and host-controlled code wrapping',()=>{
 const css=read('renderer/maimi-shell.css').split('RC.5 virtualizes')[1];
 assert.match(css,/data-error="true"/);
 assert.match(css,/data-running="true"/);
 assert.match(css,/overflow-wrap:anywhere/);
 assert.match(css,/trajectory-detail-panel/);
 assert.doesNotMatch(css,/(?:^|[;{\s])(?:min-|max-)?height:|programContent|data-virtual-spacer|display:contents/);
});
