// Web-only presentation in the registered DSH slots. The workspace owns all
// conversation and account state. No network, model or skill operation here.
function installWorkspace(ctx,require) {
  const {createElement:h,useEffect,useRef,useState}=require('react');
  let ornaments;
  ctx.effect(()=>{
   const sheet=document.createElement('style');
   sheet.dataset.megmeetWorkspace='rc5';
   sheet.textContent="{{MAIMI_WORKSPACE_CSS}}";
   document.head.append(sheet);
   return ()=>{sheet.remove();document.querySelector('dialog.mm-seasons')?.close()};
  },'megmeet: web workspace style');
  function greeting(hour){
   const time=hour<5||hour>=18?'晚上好':hour<12?'上午好':'下午好';
   return time+'，今天想完成什么？';
  }
  // DSH's placeholder slot receives only a session ID. Match stock strings at
  // the view layer to retain plugin, plan, queue and blocked-state guidance.
  const prompts=new Map([
   ['描述你想要构建的内容, / 调用指令, @ 文件或对话','输入问题，或拖入文件。按 @ 引用文件或对话'],
   ['发消息或创建任务, / 调用指令, @ 文件或对话','继续提问，或拖入文件。按 @ 引用文件或对话'],
   ['Describe what you want to build, / commands, @ files or sessions','Ask a question or drop a file. Type @ to reference a file or chat'],
   ['Message or run a task, / commands, @ files or sessions','Ask a follow-up or drop a file. Type @ to reference a file or chat'],
  ]);
  const presetHints=new Map([
   ['选择新任务使用的 Agent 预设','处理文件和表格用标准模式，日常问答可选聊天模式'],
   ['选择继续本任务使用的 Agent 预设','处理文件和表格用标准模式，日常问答可选聊天模式'],
   ['Choose the agent preset for your new task','Use Standard for files and spreadsheets, or Chat for questions.'],
   ['Choose the agent preset this task continues with','Use Standard for files and spreadsheets, or Chat for questions.'],
  ]);
  // The host also renders old turns. Explain only exact service diagnostics
  // inside its status component, retaining the original text and error code.
  const failureHints=new Map([
   ['history temporarily unavailable','对话记录暂时不可用。请先核对已有结果，稍后刷新页面。'],
   ['上一次使用附件的操作结果尚未确认。请先核对任务是否完成，再决定是否重试。','可在“轨迹”中查看最后一步，并检查工作区里是否已有结果文件。'],
   ['上一次使用附件的操作结果尚未确认，请先核对任务状态。','请查看“轨迹”和工作区里的结果文件，避免重复提交。'],
   ['工作区暂时无法继续使用这份附件。请先核对上一项任务的状态，再重试。','请查看“轨迹”和工作区里的结果文件，避免重复提交。'],
  ]);
  function statusHelp(anchor){
   const root=anchor?.closest('[data-conversation-variant="main"]');
   if(!root?.querySelectorAll || typeof MutationObserver==='undefined')return;
   const row='[role="status"][class*="_turnErrorRow"]';
   const message='[class*="_turnErrorMessage"]';
   function explain(status){
    const label=status.querySelector(message);
    const hint=label?.childNodes.length===1 && label.firstChild.nodeType===3
     && failureHints.get(label.firstChild.data);
    clear(status);
    if(hint){
     status.dataset.maimiHint=hint;
     if(!status.hasAttribute('aria-description'))status.setAttribute('aria-description',hint);
    }
   }
   function clear(status){
    if(!status.dataset.maimiHint)return;
    if(status.getAttribute('aria-description')===status.dataset.maimiHint)status.removeAttribute('aria-description');
    delete status.dataset.maimiHint;
   }
   function added(el){
    if(el.matches(row))explain(el);
    else if(el.childElementCount)el.querySelectorAll(row).forEach(explain);
   }
   // Skip the composer and avoid rescanning a thread on streamed tokens.
   const watch=new MutationObserver(records=>{
    for(const record of records){
     const parent=record.target.nodeType===3?record.target.parentElement:record.target;
     if(!parent)continue;
     if(parent.matches(message)){
      const status=parent.closest(row);
      if(status)explain(status);
     }else if(record.type==='childList' && !parent.closest('[data-composer-seat]')){
      for(const item of record.addedNodes)if(item.nodeType===1)added(item);
     }
    }
   });
   root.querySelectorAll(row).forEach(explain);
   watch.observe(root,{childList:true,subtree:true,characterData:true});
   return ()=>{watch.disconnect();root.querySelectorAll('[data-maimi-hint]').forEach(clear)};
  }
  // The native picker and drop target share the same DSH intake. Keep its
  // limits, pending gate, retry and removal handlers authoritative.
  const picker='input[type="file"][multiple]';
  function FileFeedback(){
   function choose(event){
    const seat=event.currentTarget.closest('[data-composer-seat]');
    if(!seat?.closest('[data-conversation-variant="main"]'))return;
    const input=seat.querySelector('[data-composer-card] '+picker);
    if(input?.isConnected && !input.disabled)input.click();
   }
   return h('div',{'data-maimi-files':''},
    h('button',{type:'button',onClick:choose,title:'选择要添加的文件'},
     h('svg',{viewBox:'0 0 24 24',width:15,height:15,fill:'none',stroke:'currentColor',
      strokeWidth:1.8,strokeLinecap:'round','aria-hidden':true,focusable:false},
      h('path',{d:'M20 12l-8 8a6 6 0 0 1-8.5-8.5l9-9a4 4 0 0 1 5.7 5.7l-9 9a2 2 0 0 1-2.8-2.8L15 6'})),
     h('span',null,'添加附件')),
    h('span',{role:'status','aria-atomic':true}));
  }
  function fileFeedback(seat,card){
   const dock=seat.querySelector('[data-maimi-files]');
   if(!dock)return;
   const input=card.querySelector(picker);
   const button=dock.querySelector('button');
   const caption=button.querySelector('span');
   const images=!!input?.accept && input.accept.split(',').every(x=>x.trim().startsWith('image/'));
   const name=images?'添加图片':'添加附件';
   if(caption.textContent!==name){
    caption.textContent=name;
    button.title=images?'选择要添加的图片':'选择要添加的文件';
   }
   const blocked=!input||input.disabled;
   if(button.disabled!==blocked)button.disabled=blocked;
   const rail=card.querySelector('[class$="_rail"][role="group"]');
   const items=rail?.querySelectorAll(':scope > [class$="_item"]')||[];
   let errors=0,waiting=0,refused=false,duplicate=false;
   // Only compare the names already displayed in this draft, in memory.
   // Never change attachment IDs or repeat names in the status message.
   const names=new Set();
   for(const item of items){
    const title=item.querySelector('[class*="_card"][title]')?.title||item.querySelector('[class$="_imageItem"] img[alt]')?.alt;
    if(title){
     const key=title.normalize('NFC').toLowerCase();
     if(names.has(key))duplicate=true;
     names.add(key);
    }
    if(item.querySelector('[class*="_metaFailed"],[class*="_thumbnailFailed"]')){
     errors++;
     if(item.querySelector('[class*="_thumbnailRefused"]'))refused=true;
    }else if(item.querySelector('[class$="_progressTrack"],[class$="_spinner"]'))waiting++;
   }
   const status=dock.querySelector('[role="status"]');
   let state='',text='';
   if(errors){
    state='error';text=errors+' 个附件未上传。'+(refused?'请查看提示并移除失败项':'点击失败项重试，或移除后再发送');
   }else if(waiting){
    state='pending';text='正在上传，剩余 '+waiting+' 个。完成后可发送';
   }else if(card.querySelector('button[data-sending]')){
    state='pending';text='正在发送，请稍候';
   }else if(items.length){
    state=duplicate?'duplicate':'ready';
    text='已添加 '+items.length+' 个附件'+(duplicate?'，有同名文件，请核对后发送':'');
   }
   if(status.textContent!==text){
    status.dataset.fileState=state;
    status.textContent=text;
   }
  }
  function composerCopy(anchor){
   const seat=anchor?.closest('[data-composer-seat]');
   if(!seat?.querySelector || typeof MutationObserver==='undefined')return;
   const card=anchor.closest('[data-composer-card]');
   if(!card)return;
   // Only stock UI labels. Keep the host's text nodes, permission values,
   // native options, disabled state, confirmations and click handlers.
   function update(){
    fileFeedback(seat,card);
    const editor=card.querySelector('[data-composer-input]');
    const copy=prompts.get(editor?.getAttribute('data-placeholder'));
    if(copy){
     if(prompts.has(editor.getAttribute('aria-label')))editor.setAttribute('aria-label',copy);
     const caption=card.querySelector('[data-composer-placeholder]');
     // The built-in slot wraps its fallback in an inline span. Do not
     // replace a custom plugin's placeholder or any descendant markup.
     const fallback=caption?.querySelector(':scope > span[data-slot="conversation.input.placeholder"][data-plugin="@deepseek-ai/dsh-client-ui-conversation"]:only-child');
     const label=(fallback||caption)?.firstChild;
     if(label?.nodeType===3 && !label.nextSibling && prompts.has(label.data))label.data=copy;
    }
    const access=card.querySelector('button[aria-label="访问模式，当前：工作区内修改"]');
    const name=access?.querySelector('[class*="_triggerLabel"]')?.firstChild;
    if(name?.nodeType===3 && !name.nextSibling && name.data==='工作区内修改'){
     name.data='可改工作区文件';
     access.setAttribute('aria-label','文件权限，当前可修改工作区内的文件');
    }
    for(const button of seat.querySelectorAll('button[title]')){
     const hint=presetHints.get(button.title);
     if(hint)button.title=hint;
    }
   }
   // Ignore editing and decoration updates. Observe stock UI state changes
   // only inside this single composer, disconnecting when the slot unmounts.
   const watch=new MutationObserver(records=>{
    if(records.some(({target,attributeName})=>attributeName==='data-placeholder'
      || !target.closest('[data-composer-overlay], [contenteditable], [data-maimi-files]')))update();
   });
   watch.observe(seat,{subtree:true,childList:true,attributes:true,
    attributeFilter:['data-placeholder','aria-label','title','disabled','accept','data-sending']});
   update();
   return ()=>watch.disconnect();
  }
  function Hero() {
   // Keep the illustration decorative. Nothing in the startup path waits for its mask to load.
   return h('span',{'data-megmeet-home':''},
    h('span',{className:'mm-home-art','aria-hidden':true},
     h('svg',{className:'mm-home-orbits',viewBox:'0 0 640 206',fill:'none',focusable:false},
      h('g',{stroke:'currentColor',strokeWidth:.9},
       h('ellipse',{cx:318,cy:110,rx:263,ry:43,transform:'rotate(-11 318 110)',strokeDasharray:'135 10 4 8 310 15 4 8 320 8 2 7 180',opacity:.38}),
       h('ellipse',{cx:318,cy:117,rx:221,ry:66,transform:'rotate(-8 318 117)',strokeDasharray:'2 6',opacity:.46}),
       h('path',{d:'M24 134h109m365-31h106M93 151h110m279-98h88M172 35v110m300-84v94M51 139v11M544 96v15',strokeDasharray:'3 5',opacity:.32}),
       h('path',{d:'M114 84h16m-8-8v16m378 41h10m-5-5v10M73 163h8m-4-4v8M438 29h8m-4-4v8m-250 85h-9m4-4v8',opacity:.85}),
       h('path',{d:'M90 177l119-36M131 176l100-30M154 182l62-17M174 153l36-11',opacity:.35}),
       h('circle',{cx:536,cy:49,r:8,opacity:.65}),h('path',{d:'M525 53l22-8'})),
      h('g',{fill:'currentColor'},
       h('circle',{cx:99,cy:112,r:1.7}),h('circle',{cx:167,cy:58,r:1.6}),
       h('circle',{cx:212,cy:78,r:1.7}),h('circle',{cx:407,cy:168,r:1.6}),
       h('circle',{cx:558,cy:79,r:1.8}),h('circle',{cx:54,cy:101,r:1.2})),
      h('path',{className:'mm-home-stars',d:'M204 40q1 8 9 9-8 1-9 9-1-8-9-9 8-1 9-9M488 78q1 7 8 8-7 1-8 8-1-7-8-8 7-1 8-8'})),
     h('span',{className:'mm-home-voyage'})),
    h('span',{className:'mm-home-greeting',role:'heading','aria-level':1},greeting(new Date().getHours())));
  }
  // Plain-language drafts, never commands or skill grants. The employee chooses
  // the content, model and tools and decides whether to send through the real card.
  const tasks=[
   ['minutes','整理纪要','请把以下会议内容整理成纪要，列出结论、待办、负责人和截止日期。未确定的事项请标为待确认。\n\n',
    'M9 5H6a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-3M9 3h6v4H9zM8 12h8M8 16h5'],
   ['mail','起草邮件','请根据以下要点起草一封商务邮件，写明主题、关键事项和希望对方采取的下一步行动。\n\n',
    'M5 5h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM3 7l8 6a2 2 0 0 0 2 0l8-6'],
   ['sheet','分析表格','请分析我提供的 Excel 表格，先核对统计口径、缺失值和重复项，再归纳趋势和异常，注明对应的工作表及数据依据。\n\n',
    'M4 4v16h16M8 16v-5M13 16V6M18 16V9'],
   ['slides','制作演示','请根据以下材料制作一份 PowerPoint（PPT）汇报，先给出逐页标题、核心结论和图表建议，待我确认后再生成演示文件。\n\n',
    'M3 4h18M5 4v11h14V4M12 15v3m-4 3 4-3 4 3M8 11l3-3 2 2 3-3'],
   ['document','处理文档','请整理我提供的 Word 文档，梳理标题层级、提炼摘要，标注表述不清或前后不一致的地方，保留原始数据和事实。\n\n',
    'M6 3h8l5 5v13H5V3h1ZM14 3v6h5M9 13h6M9 17h4'],
   ['translate','翻译润色','请翻译并润色以下内容，保留专业术语、型号、数字和单位。请先确认目标语言与使用场景，再给出译文。\n\n',
    'M3 6h12M9 3v3m3 0c-1 5-4 9-9 12M6 10l5 5m1 6 5-12 5 12m-8-4h6'],
  ];
  const editable='[data-composer-card] [data-composer-input][contenteditable="true"]';
  function homeEditor(button) {
   const seat=button.closest('[data-composer-seat]');
   if(!seat?.closest('[data-conversation-variant="main"][data-content-phase="hero"]'))return null;
   return seat.querySelector(editable);
  }
  // Remember DOM endpoints, not the selected text. A prefix changes only the
  // length before each endpoint. Never rebuild the editor or its inline chips.
  function rememberSelection(editor) {
   const selection=editor.ownerDocument.getSelection();
   if(!selection || !editor.contains(selection.anchorNode) || !editor.contains(selection.focusNode))return null;
   const point=(node,offset)=>({node,tail:nodeLength(node)-offset});
   return [point(selection.anchorNode,selection.anchorOffset),point(selection.focusNode,selection.focusOffset)];
  }
  function nodeLength(node) {
   return node.nodeType===3 ? node.length : node.childNodes.length;
  }
  function returnToDraft(editor,points) {
   editor.focus({preventScroll:true});
   if(!points || !points.every(({node,tail})=>editor.contains(node) && nodeLength(node)>=tail))return;
   const [a,b]=points;
   editor.ownerDocument.getSelection()?.setBaseAndExtent(a.node,nodeLength(a.node)-a.tail,b.node,nodeLength(b.node)-b.tail);
  }
  function TemplateMenu({input,inputActions,ime}) {
   const dialog=useRef(null);
   const [choice,setChoice]=useState(0);
   const [preview,setPreview]=useState(null);
   const [undo,setUndo]=useState(null);
   const [notice,setNotice]=useState('');
   const valid=record=>record && record.owner===inputActions && record.rev===input.draftRev;
   const canUndo=valid(undo) && input.draft.startsWith(undo.prompt);
   // Session switches, edits and native undo invalidate the pending operation.
   useEffect(()=>{
    if(preview && !valid(preview)) {
     dialog.current?.close();
     setPreview(null);
    }
    if(undo && !canUndo)setUndo(null);
    setNotice('');
   },[inputActions,input.draftRev]);
   useEffect(()=>{
    if(valid(preview) && dialog.current && !dialog.current.open)dialog.current.showModal();
   },[preview]);
   function open(event) {
    const editor=homeEditor(event.currentTarget);
    if(!editor || ime.current || !dialog.current?.showModal)return;
    const span=inputActions.captureInsertion();
    if(span.draftRev!==input.draftRev)return;
    setPreview({owner:inputActions,rev:span.draftRev,editor,points:rememberSelection(editor)});
    setNotice('');
   }
   function change(event,remove) {
    const record=remove?undo:preview;
    const editor=homeEditor(event.currentTarget);
    const prompt=tasks[choice][2];
    if(!remove)dialog.current.close();
    if(!editor || ime.current || !valid(record) || record.editor!==editor ||
       (remove && !canUndo) || inputActions.captureInsertion().draftRev!==record.rev ||
       !inputActions.insertText(remove?'':prompt,{start:0,end:remove?record.prompt.length:0,draftRev:record.rev})) {
     setNotice('未更改草稿，请核对内容后重试。');
     return;
    }
    // DSH inserts one paste-history step. Only its immediate successor may
    // remove this exact prefix. Later edits stay under native undo control.
    setUndo(remove?null:{...record,rev:record.rev+1,prompt});
    returnToDraft(editor,record.points);
   }
   return h('div',{className:'mm-template'},
    canUndo?h('div',{className:'mm-template-applied'},
     h('span',{role:'status'},'已套用「'+tasks[choice][1]+'」'),
     h('button',{type:'button',onClick:e=>change(e,true)},'撤销模板')):
    h('button',{type:'button','aria-haspopup':'dialog',onClick:open},
     h('svg',{viewBox:'0 0 24 24',width:16,height:16,fill:'none',stroke:'currentColor',strokeWidth:1.7,
      strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true},h('path',{d:'M5 3h14v18H5zM9 8h6M9 12h6M9 16h3'})),
     '套用模板'),
    notice && h('span',{role:'status'},notice),
    h('dialog',{className:'mm-template-dialog',ref:dialog,'aria-label':'套用模板',onClose:()=>setPreview(null)},
     preview && h('div',null,
      h('h2',null,'套用模板'),
      h('div',{className:'mm-template-grid',role:'group','aria-label':'选择办公任务'},
       ...tasks.map(([id,label],index)=>h('button',{key:id,type:'button','aria-pressed':choice===index,
        onClick:()=>setChoice(index)},label))),
      h('p',{className:'mm-template-preview','aria-live':'polite'},tasks[choice][2].trim()),
      h('p',null,'指令会加在原文前，保留附件。确认后由你发送。'),
      h('div',{className:'mm-template-actions'},
       h('button',{type:'button',onClick:()=>dialog.current.close()},'取消'),
       h('button',{type:'button',onClick:e=>change(e,false)},'插入原文前')))));
  }
  function HomeTasks({input,inputActions}) {
   const root=useRef(null),ime=useRef(false);
   useEffect(()=>{
    const seat=root.current?.closest('[data-composer-seat]');
    if(!seat)return;
    const composing=event=>{
     if(event.target.closest('[data-composer-input]'))ime.current=event.type==='compositionstart';
    };
    seat.addEventListener('compositionstart',composing,true);
    seat.addEventListener('compositionend',composing,true);
    return ()=>{
     ime.current=false;
     seat.removeEventListener('compositionstart',composing,true);
     seat.removeEventListener('compositionend',composing,true);
    };
   },[inputActions]);
   if(!input || !inputActions?.captureInsertion || !inputActions.insertText) return null;
   const busy=input.phase!=='plain';
   const filled=input.draft.length>0 || !!input.occurrences?.length || busy;
   const compact=input.attachmentIds.length>0 || input.draft.length>96;
   function choose(event,prompt) {
    const editor=homeEditor(event.currentTarget);
    if(!editor || filled || ime.current)return;
    const span=inputActions.captureInsertion();
    if(span.draftRev!==input.draftRev || span.start!==0 || span.end!==0) return;
    if(inputActions.insertText(prompt,span)) editor.focus({preventScroll:true});
   }
   return h('div',{ref:root,'data-maimi-home-tasks':'','data-compact':compact?'':undefined,
    'data-writing':filled?'':undefined,'aria-hidden':busy||undefined,
    onPointerDown:event=>{if(ime.current)event.preventDefault();},
    onMouseDown:event=>{if(!event.target.closest('dialog'))event.preventDefault();}},
    !filled && h('div',{className:'mm-home-list',role:'group','aria-label':'常用办公任务'},
     ...tasks.map(([id,label,prompt,icon])=>h('button',{key:id,type:'button','data-maimi-task':id,
      title:'填入“'+label+'”模板，可修改后发送',onClick:event=>choose(event,prompt)},
      h('svg',{viewBox:'0 0 24 24',width:17,height:17,fill:'none',stroke:'currentColor',
       strokeWidth:1.7,strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true,focusable:false},
       h('path',{d:icon})),label))),
    filled && !busy && h(TemplateMenu,{input,inputActions,ime}));
  }
  // The artwork is part of the pinned client. Keep its namespace local and
  // defer calendar work until the composer is mounted or settings are opened.
  function seasons(){
   if(ornaments)return ornaments;
   const host=window;
   const local={
    addEventListener:host.addEventListener.bind(host),
    removeEventListener:host.removeEventListener.bind(host),
    ResizeObserver:host.ResizeObserver,
    requestAnimationFrame:host.requestAnimationFrame?.bind(host),
    cancelAnimationFrame:host.cancelAnimationFrame?.bind(host),
    get innerWidth(){return host.innerWidth}
   };
   ornaments=(function(window){
    /*{{MAIMI_CALENDAR_JS}}*/
    return window.megmeetSeasons;
   })(local);
   return ornaments;
  }
  function Decoration(){
   const root=useRef(null);
   useEffect(()=>statusHelp(root.current),[]);
   useEffect(()=>{
    if(root.current?.closest('[data-conversation-variant="main"]'))return composerCopy(root.current);
   },[]);
   useEffect(()=>{
    const node=root.current;
    if(!node?.closest('[data-conversation-variant="main"]'))return;
    let dispose,stopped=false;
    const load=()=>{if(!stopped&&node.isConnected)dispose=seasons()?.mount(node)};
    const idle=typeof window.requestIdleCallback==='function'&&typeof window.cancelIdleCallback==='function';
    const handle=idle?window.requestIdleCallback(load,{timeout:1800}):window.setTimeout(load,100);
    return ()=>{
     stopped=true;
     if(idle)window.cancelIdleCallback(handle);
     else window.clearTimeout(handle);
     dispose?.();
    };
   },[]);
   return h('div',{ref:root,className:'mm-festival','aria-hidden':true});
  }
  const themes={
   system:['跟随系统','light','M3 4h18v13H3zM8 21h8m-4-4v4'],
   light:['浅色','dark','M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5'],
   dark:['深色','system','M20.8 14A9 9 0 0 1 10 3.2 9 9 0 1 0 20.8 14Z'],
  };
  function tool(name,title,path,action){
   return h('button',{type:'button','data-maimi-tool':name,title,'aria-label':title,onClick:action},
    h('svg',{viewBox:'0 0 24 24',width:17,height:17,fill:'none',stroke:'currentColor',strokeWidth:1.7,
     strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true,focusable:false},h('path',{d:path})));
  }
  function AppearanceTools({wide,useTheme,setTheme}){
   const preference=useTheme(state=>state.preference);
   const [name,next,icon]=themes[preference]||themes.system;
   return h('div',{'data-maimi-appearance':wide?'wide':'rail',role:'group','aria-label':'外观'},
    wide && tool('seasons','设置节日装饰','M11 2c0 6-3 9-9 9 6 0 9 3 9 9 0-6 3-9 9-9-6 0-9-3-9-9ZM19 2v5m-2.5-2.5h5M19 16v5m-2.5-2.5h5',
     ()=>seasons()?.openSettings()),
    tool('theme','外观 · 当前'+name+'，切换至'+themes[next][0],icon,()=>setTheme(next)));
  }
   ctx.slots.inject('conversation.hero.brand.mark',()=>ctx.slots.register({
    name:'conversation.hero.brand.mark',
   },Hero));
   ctx.slots.inject('conversation.input.dock',()=>ctx.slots.register({
    name:'conversation.input.dock',id:'maimi-home-tasks',order:100,
   },HomeTasks));
   ctx.slots.inject('conversation.input.dock',()=>ctx.slots.register({
    name:'conversation.input.dock',id:'maimi-file-feedback',order:101,
   },FileFeedback));
   ctx.slots.inject('conversation.input.overlay',()=>ctx.slots.register({
    name:'conversation.input.overlay',id:'maimi-seasons',
   },Decoration));
   ctx.inject(['theme'],scope=>scope.slots.inject('sidebar.footer.action',()=>scope.slots.register({
    name:'sidebar.footer.action',id:'maimi-appearance',order:100,
    inject:()=>({setTheme:id=>scope.theme.setTheme(id)}),
   },AppearanceTools)));
}
