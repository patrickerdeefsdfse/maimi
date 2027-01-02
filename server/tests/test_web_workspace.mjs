/** Run offline in a checkout, or point MAIMI_WORKSPACE_CLIENT at a rendered module. */
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {createHash} from 'node:crypto';
const dir=new URL('../worker/dsh/plugins/company-ui/',import.meta.url);
const read=name=>readFileSync(new URL(name,dir));
const text=name=>read(name).toString().replaceAll('\r\n','\n');
const sha=body=>createHash('sha256').update(body).digest('hex');
const assets=JSON.parse(text('client-assets.json'));
function wordmark(){
 // The Windows build supplies the original asset. An independent
 // checkout has the very same SVG with LF line endings in the portal.
 try {
  return read('../../../../../desktop/shell/renderer/megmeet-wordmark.svg');
 } catch (error) {
  if(error.code!=='ENOENT')throw error;
  const source=Buffer.from(text('../../../../gateway/app/portal_theme/home-brand.svg'));
  const pin=assets.assets['wordmark.svg'];
  assert.equal(sha(source),pin.portal_sha256);
  const original=Buffer.from(source.toString().replaceAll('\n','\r\n'));
  assert.equal(sha(original),pin.sha256);
  return original;
 }
}
function rendered(){
 if(process.env.MAIMI_WORKSPACE_CLIENT)return readFileSync(process.env.MAIMI_WORKSPACE_CLIENT,'utf8');
 const css=text('workspace.css')+'\n'+text('maimi-seasons.css');
 const ui=text('workspace.js').replace('"{{MAIMI_WORKSPACE_CSS}}"',()=>JSON.stringify(css))
  .replace('/*{{MAIMI_CALENDAR_JS}}*/',()=>text('maimi-seasons.js'));
 return text('client.template.js')
  .replace('/*{{MAIMI_WORKSPACE_JS}}*/',()=>ui)
  .replace('{{MAIMI_SAMPLE_HOST}}','192.0.2.14')
  .replace('{{MAIMI_ASSET:wordmark.svg}}',wordmark().toString('base64'))
  .replace('{{MAIMI_ASSET:voyage-ship.webp}}',read('voyage-ship.webp').toString('base64'))
  .replace('{{MAIMI_ASSET:megmeet-voyage.png}}',read('megmeet-voyage.png').toString('base64'));
}
const code=rendered();
function harness(){
 let module;
 const controls=new Map(),effects=[],states=[],styles=[],deferred=[],changes=[],calls=[];
 const window={__ModuleLoader__:{load:record=>{module=record}},addEventListener(){},removeEventListener(){},
  setTimeout:fn=>deferred.push(fn),clearTimeout:handle=>{deferred[handle-1]=null}};
 const document={head:{append:style=>styles.push(style)},body:{},querySelector:()=>null,
  createElement:tag=>{assert.equal(tag,'style');return {dataset:{},remove(){styles.splice(styles.indexOf(this),1)}}}};
 const sandbox={window,document,URL,fetch:()=>assert.fail('No requests permitted'),
  __MEGMEET_ATTACH_CONNECTION_R90__:()=>calls.push('attach'),
  __MEGMEET_WEB_SESSION__:{resume:()=>calls.push('resume'),logout:async()=>calls.push('logout')}};
 const react={createElement:(name,props,...children)=>({name,props,children}),
  useState:init=>[states.length?states.shift():init,()=>{}],useEffect:fn=>effects.push(fn),
  useLayoutEffect:()=>{},useRef:current=>({current})};
 runInNewContext(code,sandbox);
 const ui=module.factory(key=>({'react':react,'react-dom':{createPortal:node=>node},
  'react/jsx-runtime':{jsx:(name,props)=>({name,props})}})[key]);
 const ctx={effect:(fn,label)=>{if(label==='megmeet: web workspace style')effects.push(fn)},on(){},get(){},
  inject:(deps,install)=>{if(!deps.includes('uiConversation'))install(ctx)},
  slots:{inject:(_,attach)=>{const result=attach();if(result?.next)Array.from(result)},
   register:(spec,render)=>{controls.set(spec.id||spec.name,{...spec,render})}},
  inputTriggers:{registerSource:item=>controls.set(item.name+'-trigger',item)},
  theme:{setTheme:id=>changes.push(id)}};
 ui.apply(ctx);
 return {controls,changes,states,styles,calls,effects,window,deferred,sandbox};
}
function nodes(node){
 return !node||typeof node!=='object'?[]:[node,...(node.children||[]).flatMap(nodes)];
}
test('web entry contains the reviewed green logo and voyage, and only static styles',()=>{
 assert.equal(sha(code),assets.release_sha256);
 assert.ok(!code.includes('{{MAIMI_'));
 const {controls,effects,styles}=harness();
 const mark=controls.get('sidebar.brand.mark').render().props.children.props;
 assert.equal(sha(Buffer.from(mark.src.split(',')[1],'base64')),assets.assets['wordmark.svg'].sha256);
 assert.equal(mark.alt,'MEGMEET');
 const hero=controls.get('conversation.hero.brand.mark').render();
 assert.match(hero.children[1].children[0],/^(上午好|下午好|晚上好)，今天想完成什么？$/);
 const cleanup=effects.shift()();
 const css=styles[0].textContent;
 const image=css.match(/data:image\/png;base64,([A-Za-z0-9+/=]+)/)[1];
 assert.equal(sha(Buffer.from(image,'base64')),assets.assets['megmeet-voyage.png'].sha256);
 const ship=Buffer.from(css.match(/data:image\/webp;base64,([A-Za-z0-9+/=]+)/)[1],'base64');
 assert.equal(sha(ship),assets.assets['voyage-ship.webp'].sha256);
 assert.deepEqual(ship,read('../../../../../desktop/shell/renderer/voyage-ship.webp'));
 assert.match(css,/@container mm-home/);
 assert.match(css,/prefers-reduced-motion/);
 assert.doesNotMatch(css,/@import|url\(['"]?https?:/);
 cleanup();assert.equal(styles.length,0);
});
test('native enterprise controls and skill trigger remain beside editable office drafts',()=>{
 const {controls}=harness();
 for(const id of ['megmeet-enterprise','megmeet-enterprise-results','megmeet-model-sync','megmeet-personal-cloud','megmeet-history-search'])assert.ok(controls.has(id));
 assert.equal(controls.get('megmeet-enterprise-trigger').trigger,'/');
 assert.ok(controls.get('maimi-home-tasks').order>controls.get('megmeet-enterprise-results').order);
});
function seat(dock,{draft='',phase='plain',main=true,editor=true,selection={},ok=true}={}){
 const input=Object.freeze({draft,phase,draftRev:8,attachmentIds:Object.freeze(['file'])});
 const writes=[];
 const actions={captureInsertion:()=>({draftRev:8,start:0,end:0,...selection}),
  insertText:text=>{writes.push(text);return ok},submit:()=>assert.fail('No auto-send'),setDraft:()=>assert.fail('No overwrites')};
 const root=dock({input,inputActions:actions,get session(){assert.fail('No conversation access')}});
 const buttons=nodes(root).filter(n=>n.name==='button');
 const event={currentTarget:{closest:()=>({closest:()=>main,querySelector:()=>editor&&{focus:()=>writes.push('focus')}})}};
 return {root,buttons,writes,click:i=>buttons[i].props.onClick(event)};
}
test('six templates fill only the active editable composer, keeping attachments intact',()=>{
 const dock=harness().controls.get('maimi-home-tasks').render;
 const titles=['整理纪要','起草邮件','分析表格','制作演示','处理文档','翻译润色'];
 for(const [i,word] of ['负责人','商务邮件','Excel','PPT','Word','目标语言'].entries()){
  const s=seat(dock);
  assert.equal(s.root.props['data-compact'],'');
  assert.deepEqual(s.buttons.map(b=>b.children.at(-1)),titles);
  assert.equal(s.buttons[i].props.type,'button');
  s.click(i);
  assert.ok(s.writes[0].startsWith('请')&&s.writes[0].includes(word));
  assert.deepEqual(s.writes.slice(1),['focus']);
 }
});
test('embedded, busy and stale composers cannot receive a task, drafts require preview',()=>{
 const dock=harness().controls.get('maimi-home-tasks').render;
 for(const options of [{main:false},{editor:false},{selection:{draftRev:9}},{selection:{start:1,end:1}},{selection:{end:3}}]){
  const s=seat(dock,options);s.click(0);assert.equal(s.writes.length,0);
 }
 for(const phase of ['sending','submitting','adjudicating','claimed']){
  const s=seat(dock,{phase,draft:'原有文字'});
  assert.equal(s.buttons.length,0);
  assert.ok(!s.root.children.some(n=>typeof n?.name==='function'));
 }
 for(const draft of ['原有文字','长文'.repeat(90)]){
  const s=seat(dock,{draft});
  assert.equal(s.buttons.length,0);
  const menu=s.root.children.find(n=>typeof n?.name==='function');
  const view=menu.name(menu.props);
  const buttons=nodes(view).filter(n=>n.name==='button');
  assert.equal(buttons.length,1);
  assert.equal(buttons[0].children.at(-1),'套用模板');
  assert.equal(buttons[0].props['aria-haspopup'],'dialog');
  assert.equal(buttons[0].props.type,'button');
  assert.deepEqual(s.writes,[]);
 }
 assert.equal(dock({}),null);
});
test('appearance cycles the native theme; no footer avatar is added',()=>{
 const {controls,changes}=harness();
 const control=controls.get('maimi-appearance');
 for(const preference of ['system','light','dark']){
  const view=control.render({wide:true,useTheme:select=>select({preference}),...control.inject()});
  assert.ok(!nodes(view).some(n=>n.name==='img'));
  const buttons=nodes(view).filter(n=>n.name==='button');
  assert.deepEqual(buttons.map(n=>n.props['data-maimi-tool']),['seasons','theme']);
  buttons[1].props.onClick();
 }
 assert.deepEqual(changes,['light','dark','system']);
});
test('browser idle fallback cancels its own decorations without exposing globals',()=>{
 const {controls,effects,window,deferred}=harness();
 const layer=controls.get('maimi-seasons').render();
 layer.props.ref.current={closest:()=>true,isConnected:true};
 const stop=effects.at(-1)();
 assert.equal(deferred.length,1);stop();
 assert.equal(deferred[0],null);
 assert.equal(window.megmeetCalendar,undefined);
});
test('the web status helper keeps diagnostics intact and never annotates user messages',()=>{
 const {sandbox,effects,controls}=harness();
 let notify,stopped=false;
 sandbox.MutationObserver=class{
  constructor(fn){notify=fn}
  observe(){}
  disconnect(){stopped=true}
 };
 const holder={};
 const root={querySelectorAll:()=>[status]};
 const diagnostic={nodeType:3,data:'history temporarily unavailable'};
 const span={firstChild:diagnostic,childNodes:[diagnostic],matches:()=>true,closest:()=>status};
 diagnostic.parentElement=span;
 const status={dataset:{},querySelector:()=>span,hasAttribute:key=>key in holder,
  getAttribute:key=>holder[key],setAttribute:(key,value)=>holder[key]=value,removeAttribute:key=>delete holder[key]};
 const overlay=controls.get('maimi-seasons').render();
 overlay.props.ref.current={closest:()=>root};
 const dispose=effects[1]();
 assert.match(status.dataset.maimiHint,/对话记录暂时不可用/);
 assert.equal(diagnostic.data,'history temporarily unavailable');
 assert.equal(holder['aria-description'],status.dataset.maimiHint);
 diagnostic.data='工作区暂时无法继续使用这份附件。请先核对上一项任务的状态，再重试。';
 notify([{type:'characterData',target:diagnostic}]);
 assert.match(status.dataset.maimiHint,/轨迹/);
 diagnostic.data='其他错误';
 notify([{type:'characterData',target:diagnostic}]);
 assert.deepEqual(status.dataset,{});
 assert.deepEqual(holder,{});
 const ordinary={nodeType:3,parentElement:{matches:()=>false},get data(){assert.fail('No transcript reads')}};
 notify([{type:'characterData',target:ordinary}]);
 dispose();
 assert(stopped);
});
test('account, download, capability checks, reconnect and sign out remain reachable',async()=>{
 const {controls,states,calls}=harness();
 for(const allowed of [false,true]){
  states.push(true,true,{status:'idle_released'},'',{capabilities:{plugin_admin:allowed}});
  const tree=nodes(controls.get('megmeet-web-account').render({wide:true}));
  assert.equal(tree.some(n=>n.props?.href==='/maimi/admin/'),allowed);
  assert.ok(tree.some(n=>n.props?.['aria-label']==='下载 Windows 版'));
  const click=name=>tree.find(n=>n.children?.includes(name)).props.onClick();
  if(!allowed){click('重新连接工作区');await click('退出登录')}
 }
 assert.deepEqual(calls,['attach','resume','logout']);
});
