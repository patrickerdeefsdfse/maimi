import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';

const read=name=>readFileSync(new URL('../shell/'+name,import.meta.url));
const code=read('maimi/native-desktop-ui/client.js').toString();
const css=read('renderer/maimi-home.css').toString();
test('offline festivals follow the local calendar across the 2027 lunar boundary, leap month and off switch',()=>{
 const window={};
 runInNewContext(read('renderer/maimi-seasons.js').toString(),{window,Intl:{}});
 const {today,list}=window.megmeetCalendar;
 assert.equal(list.length,21);
 for(const [date,expected] of [['2027-02-04','off'],['2027-02-05','spring'],['2027-02-12','spring'],
   ['2027-02-13','off'],['2027-02-20','lantern'],['2027-02-21','off'],['2028-05-28','dragon'],
   ['2028-06-27','off'],['2028-10-03','moon'],['2031-01-01','laba']]){
  const local=new Date(date+'T12:00:00');
  assert.equal(today(local,'cn'),expected,date);
  assert.equal(today(local,'off'),'off');
 }
});
function home(hooks={}){
 let module,hero,dock;
 const window={__ModuleLoader__:{load:record=>{module=record}}};
 const document={head:{querySelector:()=>null}};
 runInNewContext(code,{window,document});
 const ui=module.factory(()=>({useRef:current=>({current}),useEffect:()=>{},...hooks,createElement:(name,props,...children)=>({name,props,children})}));
 ui.apply({effect:()=>{},inject:()=>{},slots:{
  inject:(name,fn)=>{if(name==='conversation.hero.brand.mark'||name==='conversation.input.dock')fn()},
  register:({name,id},component)=>{
   if(name==='conversation.hero.brand.mark')hero=component;
   if(id==='maimi-home-tasks')dock=component;
  },
 }});
 assert.equal(typeof hero,'function');
 assert.equal(typeof dock,'function');
 return {hero,dock};
}
function fixture({draft='',phase='plain',attachments=[],editable=true,main=true,span={},accept=true}={}){
 const {dock}=home();
 const inserted=[];
 let focused=0;
 const actions={
  captureInsertion:()=>({start:0,end:0,draftRev:4,...span}),
  insertText:(text,target)=>{inserted.push({text,target});return accept},
  submit:()=>assert.fail('template must not send'),
  setDraft:()=>assert.fail('must preserve existing draft and chips'),
 };
 const editor={focus:()=>{focused++}};
 const seat={
  closest:selector=>main&&selector.includes('data-conversation-variant="main"')&&selector.includes('data-content-phase="hero"')?{}:null,
  querySelector:selector=>editable&&selector.includes('[data-composer-input][contenteditable="true"]')?editor:null,
 };
 const event={currentTarget:{closest:selector=>selector==='[data-composer-seat]'?seat:null}};
 const root=dock({
  input:{draft,phase,draftRev:4,attachmentIds:attachments},inputActions:actions,
  get session(){assert.fail('no access to session content')},
 });
 const buttons=root.children[0]?.children??[];
 return {root,inserted,buttons,focusCount:()=>focused,click:n=>buttons[n].props.onClick(event)};
}

test('home uses the local voyage mask and a semantic greeting inside the main hero',()=>{
 const el=home().hero();
 assert.equal(el.props['data-megmeet-home'],'');
 assert.equal(el.children[0].props['aria-hidden'],true);
 assert.equal(el.children[1].props.role,'heading');
 assert.match(el.children[1].children[0],/^(上午好|下午好|晚上好)，今天想完成什么？$/);
 assert.ok(css.includes("mask: url('/megmeet-voyage.png')"));
 assert.ok(css.includes('[data-conversation-variant="main"][data-content-phase="hero"]'));
 assert.ok(css.includes('@container mm-home')&&css.includes('@media (forced-colors: active)'));
 const png=read('renderer/megmeet-voyage.png');
 assert.equal(png.readUInt32BE(16),1024);
 assert.equal(png.readUInt32BE(20),600);
});
test('six task choices insert an editable draft through the session compositor and never submit',()=>{
 const expected=['整理纪要','起草邮件','分析表格','制作演示','处理文档','翻译润色'];
 const keywords=['负责人','商务邮件','Excel','PPT','Word','目标语言'];
 for(const [i,name] of expected.entries()){
  const f=fixture();
  assert.equal(f.buttons.length,6);
  assert.equal(f.buttons[i].children.at(-1),name);
  assert.equal(f.buttons[i].props.type,'button');
  assert.equal(f.inserted.length,0);
  f.click(i);
  assert.equal(f.inserted.length,1);
  assert.equal(f.focusCount(),1);
  assert.ok(f.inserted[0].text.includes(keywords[i]));
  assert.ok(f.inserted[0].text.startsWith('请')&&f.inserted[0].text.endsWith('\n\n'));
 }
});
test('home yields to long drafts and file previews, preserving file references',()=>{
 const attachments=Object.freeze(['demo']);
 const f=fixture({attachments});
 assert.equal(f.root.props['data-compact'],'');
 f.click(2);
 assert.equal(f.inserted.length,1);
 assert.deepEqual(attachments,['demo']);
 const filled=fixture({draft:'文字'.repeat(60)});
 assert.equal(filled.root.props['data-compact'],'');
 assert.equal(filled.buttons.length,0);
 for(const state of [{draft:'草稿'},{phase:'claimed'},{phase:'sending'},{phase:'adjudicating'},{phase:'submitting'}]){
  assert.equal(fixture(state).buttons.length,0);
 }
});
test('stale, disabled, embedded and non-empty selections cannot receive a task',()=>{
 for(const options of [{main:false},{editable:false},{span:{draftRev:5}},{span:{start:2,end:2}},{span:{end:4}}]){
  const f=fixture(options);
  f.click(0);
  assert.equal(f.inserted.length,0);
  assert.equal(f.focusCount(),0);
 }
 assert.equal(home().dock({}),null);
 const declined=fixture({accept:false});
 declined.click(0);
 assert.equal(declined.focusCount(),0);
});

// Exercise the actual component callbacks with a stateful hook fixture.
// No rendering or session data outside the active composer is needed.
function templateFixture(){
 const values=[];
 let index=0;
 const {dock}=home({
  useState(initial){
   const i=index++;
   if(!(i in values))values[i]=initial;
   return [values[i],v=>{values[i]=v}];
  },
 });
 const input={draft:'两行原文\n原样保留',draftRev:7,phase:'plain',attachmentIds:Object.freeze(['a','b'])};
 const original=input.draft, calls=[];
 let revision=input.draftRev;
 const actions={
  captureInsertion:()=>({draftRev:revision,start:2,end:4}),
  insertText(text,{start,end,draftRev}){
   assert.equal(draftRev,revision);
   calls.push({start,end,text});
   input.draft=input.draft.slice(0,start)+text+input.draft.slice(end);
   input.draftRev=++revision;
   return true;
  },
  submit:()=>assert.fail('no auto-send'),setDraft:()=>assert.fail('no destructive writes'),
  removeAttachment:()=>assert.fail('no attachment removal'),
 };
 const tree=dock({input,inputActions:actions});
 const child=tree.children[1];
 assert.equal(typeof child.name,'function');
 const node={nodeType:3,get length(){return input.draft.length}};
 const selection={anchorNode:node,focusNode:node,anchorOffset:4,focusOffset:2,
  setBaseAndExtent(a,x,b,y){assert.equal(a,node);assert.equal(b,node);this.anchorOffset=x;this.focusOffset=y}};
 const editor={focus(){},ownerDocument:{getSelection:()=>selection},contains:n=>n===node};
 const event={currentTarget:{closest:()=>({closest:()=>true,querySelector:()=>editor})}};
 function nodes(n){return typeof n==='object'&&n?[n,...n.children.flatMap(nodes)]:[]}
 function click(label){
  index=0;
  const all=nodes(child.name(child.props));
  const dialog=all.find(n=>n.name==='dialog');
  dialog.props.ref.current={showModal(){},close(){}};
  const button=all.find(n=>n.name==='button'&&n.children.at(-1)===label);
  assert.equal(button?.props.type,'button',label);
  button.props.onClick(event);
 }
 return {input,original,calls,selection,click,stale:()=>revision++,ime:child.props.ime,
         switchOwner:()=>{child.props.inputActions={...actions}}};
}
test('preview prepends only the chosen instruction and undo restores the exact draft and reverse selection',()=>{
 for(const label of ['整理纪要','起草邮件','分析表格','制作演示','处理文档','翻译润色']){
  const f=templateFixture();
  f.click('套用模板');f.click(label);
  assert.equal(f.calls.length,0);
  f.click('插入原文前');
  assert.equal(f.calls.length,1);
  const {text,start,end}=f.calls[0];
  assert.equal(start,0);assert.equal(end,0);assert.ok(text.endsWith('\n\n'));
  assert.equal(f.input.draft,text+f.original);
  assert.equal(f.selection.focusOffset,text.length+2);
  assert.equal(f.selection.anchorOffset,text.length+4);
  f.click('撤销模板');
  assert.deepEqual(f.calls[1],{start:0,end:text.length,text:''});
  assert.equal(f.input.draft,f.original);
  assert.equal(f.selection.focusOffset,2);assert.equal(f.selection.anchorOffset,4);
  assert.deepEqual(f.input.attachmentIds,['a','b']);
 }
});
test('IME, session replacement and edits after preview or before undo cannot overwrite the draft',()=>{
 for(const mutate of [f=>f.stale(),f=>{f.ime.current=true},f=>f.switchOwner()]){
  const f=templateFixture();
  f.click('套用模板');mutate(f);f.click('插入原文前');
  assert.equal(f.calls.length,0);assert.equal(f.input.draft,f.original);
 }
 const f=templateFixture();
 f.click('套用模板');f.click('插入原文前');f.stale();f.click('撤销模板');
 assert.equal(f.calls.length,1);
});
