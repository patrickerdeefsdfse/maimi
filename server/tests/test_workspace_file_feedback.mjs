import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

const src=readFileSync(new URL('../worker/dsh/plugins/company-ui/workspace.js',import.meta.url),'utf8');
function fixture(){
 const controls={},effects=[];
 let watch,disposed=false,clicks=0,main=true;
 class MutationObserver{
  constructor(fn){watch=fn}
  observe(node){assert.equal(node,seat)}
  disconnect(){disposed=true}
 }
 const context={MutationObserver};
 runInNewContext(src,context);
 const react={createElement:(name,props,...children)=>({name,props,children}),useEffect:fn=>effects.push(fn),useRef:()=>({current:anchor})};
 const ctx={effect(){},inject(){},slots:{inject:(_,fn)=>fn(),register:({id},fn)=>{controls[id]=fn}}};
 context.installWorkspace(ctx,()=>react);
 const dock=controls['maimi-file-feedback']();
 const [picker,live]=dock.children;
 assert.equal(live.props.role,'status');
 assert.equal(live.props['aria-atomic'],true);
 assert.equal(picker.props.type,'button');
 const state={items:[],sending:false};
 const input={disabled:false,accept:'',isConnected:true,click:()=>clicks++};
 const status={textContent:'',dataset:{}},caption={textContent:'添加附件'};
 const button={disabled:false,querySelector:()=>caption};
 const view={querySelector:key=>key==='button'?button:status};
 const card={querySelector:key=>key.startsWith('input')?input:key.includes('_rail')
  ?{querySelectorAll:()=>state.items}:key.includes('data-sending')?state.sending:null};
 const seat={closest:()=>main,querySelector:key=>key==='[data-maimi-files]'?view:card.querySelector('input'),querySelectorAll:()=>[]};
 const anchor={closest:key=>key==='[data-composer-card]'?card:seat};
 controls['maimi-seasons']();
 const cleanup=effects[1]();
 function refresh(...items){
  state.items=items;watch([{target:{closest:()=>null}}]);
  return status.textContent;
 }
 return {refresh,state,input,button,caption,status,click(){
  picker.props.onClick({currentTarget:{closest:()=>seat}});return clicks;
 },embed(){main=false},close(){cleanup();assert.equal(disposed,true)}};
}
function file(title,mode='',image=false){
 return {querySelector(sel){
  if(sel.includes('_card'))return !image?{title}:null;
  if(sel.includes('_imageItem'))return image?{alt:title}:null;
  if(sel.includes('_metaFailed'))return mode==='error'||mode==='refused';
  if(sel.includes('_thumbnailRefused'))return mode==='refused';
  if(sel.includes('_progressTrack'))return mode==='upload';
  throw new Error('Unexpected query');
 }};
}
test('only the current enabled native picker receives a file action',()=>{
 const f=fixture();
 assert.equal(f.click(),1);
 f.input.disabled=true; f.refresh();
 assert.ok(f.button.disabled);assert.equal(f.click(),1);
 f.input.accept='image/png,image/jpeg';f.input.disabled=false;f.refresh();
 assert.equal(f.caption.textContent,'添加图片');
 f.input.isConnected=false;assert.equal(f.click(),1);
 f.input.isConnected=true;f.embed();assert.equal(f.click(),1);
 f.close();
});
test('upload, retryable and refused items reflect native state without any automatic action',()=>{
 const f=fixture();
 const a=file('A.pdf','upload'),b=file('B.png','error',true);
 assert.match(f.refresh(a),/正在上传.*1 个/);
 assert.match(f.refresh(a,b),/1 个附件未上传.*重试/);
 assert.doesNotMatch(f.refresh(file('c.png','refused',true)),/重试/);
 assert.equal(f.refresh(file('a')),'已添加 1 个附件');
 f.state.sending=true;assert.match(f.refresh(),/正在发送/);
 f.state.sending=false;assert.equal(f.refresh(),'');
 f.close();
});
test('same-name files are retained, announced without the name and cleared after removal',()=>{
 const f=fixture(),a=file('Q1.PNG'),b=file('q1.png','',true);
 assert.match(f.refresh(a,b),/2 个附件.*同名/);
 assert.equal(f.status.dataset.fileState,'duplicate');
 assert.doesNotMatch(f.status.textContent,/Q1/i);
 assert.deepEqual(f.state.items,[a,b]);
 assert.doesNotMatch(f.refresh(a),/同名/);
 f.close();
});
