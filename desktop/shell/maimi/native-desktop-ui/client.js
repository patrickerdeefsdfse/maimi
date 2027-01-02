// Company-owned desktop slots. No inspection of messages, workspaces or personal models.
window.__ModuleLoader__.load({
 id:'@megmeet/dsh-native-desktop-ui',
 factory:require=>{
  const {createElement:h,useEffect,useRef,useState}=require('react');
  function Mark() {
   return h('img',{src:'/megmeet-wordmark.svg',width:144,height:14,alt:'MEGMEET',draggable:false,
    'data-megmeet-sidebar-image':'wordmark-v1'});
  }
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
  // Reflect only the native attachment controls and the active submit/stop
  // button. A failed thumbnail can be non-retryable. Never read filenames,
  // tool payloads or draft text, or implicitly retry an operation.
  function composerStatus(seat,card){
   const label=seat.querySelector('[data-maimi-status]');
   if(!label)return;
   const rail=card.querySelector('[class$="_rail"][role="group"]');
   const files=rail?.querySelectorAll(':scope > [class$="_item"]').length||0;
   const errors=rail?.querySelectorAll('[class*="_metaFailed"], [class*="_thumbnailFailed"]').length||0;
   const waiting=rail?.querySelectorAll('[class$="_progressTrack"]').length||0;
   let kind='',text='';
   if(errors){
    kind='error';
    text=errors+' 个附件添加失败。请查看提示，重试或移除后再发送';
    if(rail.querySelector('[class*="_thumbnailRefused"]'))text=errors+' 个附件添加失败。请查看失败原因并移除相应附件';
   }else if(waiting){
    kind='pending';text='正在准备附件，剩余 '+waiting+' 个';
   }else if(card.querySelector('button[data-sending]')){
    kind='pending';text='正在发送，请稍候';
   }else if(files){
    kind='attached';text='已添加 '+files+' 个附件';
   }else if(card.querySelector('button[aria-label="停止生成"]:enabled')){
    kind='running';text='任务进行中，可点击停止按钮中止';
   }
   if(label.textContent!==text){
    label.dataset.maimiStatus=kind;
    label.textContent=text;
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
    composerStatus(seat,card);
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
      || !target.closest('[data-composer-overlay], [contenteditable], [data-maimi-status]')))update();
   });
   watch.observe(seat,{subtree:true,childList:true,attributes:true,attributeFilter:['data-placeholder','aria-label','title','data-sending','disabled']});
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
  // Load only the local calendar artwork, after the editor is interactive.
  let pending;
  function seasons() {
   if(window.megmeetSeasons)return Promise.resolve(window.megmeetSeasons);
   if(!pending)pending=new Promise(resolve=>{
    const css=document.createElement('link');
    css.rel='stylesheet';css.href='/maimi-seasons.css';
    const script=document.createElement('script');
    script.src='/maimi-seasons.js';script.async=true;
    script.onload=()=>resolve(window.megmeetSeasons);
    script.onerror=()=>{pending=null;script.remove();css.remove();resolve(null);};
    document.head.append(css,script);
   });
   return pending;
  }
  function Decoration(){
   const root=useRef(null);
   useEffect(()=>{
    if(root.current?.closest('[data-conversation-variant="main"]'))return composerCopy(root.current);
   },[]);
   useEffect(()=>{
    if(!root.current?.closest('[data-conversation-variant="main"]'))return;
    let dispose,stopped=false;
    const load=()=>seasons().then(api=>{
     if(!stopped && root.current)dispose=api?.mount(root.current);
    });
    const idle=window.requestIdleCallback(load,{timeout:1800});
    return ()=>{stopped=true;window.cancelIdleCallback(idle);dispose?.();};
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
     ()=>seasons().then(api=>api?.openSettings())),
    tool('theme','外观 · 当前'+name+'，切换至'+themes[next][0],icon,()=>setTheme(next)));
  }
  // DSH renders the footer list in both the expanded sidebar and the 56px rail.
  const pilotStyle=`
   [class$="_footArea"]:has(.mm-pilot-entry[data-wide]) > [class$="_footerActions"]{display:contents}
   [class$="_footArea"]:has(.mm-pilot-entry[data-wide]) > [class$="_settingsArea"]{grid-row:2}
   [class$="_footerActions"]:has(.mm-pilot-entry:not([data-wide])){flex-direction:column;align-items:center;gap:4px}
   .mm-pilot-entry,.mm-pilot{color:var(--mm-ink,CanvasText);font-family:inherit;-webkit-app-region:no-drag}
   .mm-pilot-entry,.mm-pilot button{
    display:inline-flex;align-items:center;justify-content:center;gap:8px;box-sizing:border-box;
    font-size:14px;font-weight:500;line-height:1.4;cursor:pointer;border-radius:10px;
    padding:0;background:none;border:1px solid transparent;color:var(--mm-ink,ButtonText)
   }
   .mm-pilot-entry{grid-row:1;grid-column:1/-1;flex:none;width:36px;height:36px}
   .mm-pilot-entry[data-wide]{justify-content:flex-start;width:100%;padding-inline:11px}
   .mm-pilot-entry svg,.mm-pilot .mp-mark{color:var(--mm-accent,ButtonText)}
   .mm-pilot-entry:hover,.mm-pilot button:enabled:hover{background:var(--mm-hover,ButtonFace)}
   .mm-pilot-entry:focus-visible,.mm-pilot button:focus-visible{outline:2px solid var(--mm-accent,Highlight);outline-offset:2px}
   .mm-pilot{
    --mp-bg:var(--dsw-alias-bg-layer-1,Canvas);--mp-fg:var(--mm-ink,CanvasText);
    --mp-sub:var(--mm-muted,CanvasText);--mp-accent:var(--mm-accent,CanvasText);
    --mp-line:var(--mm-line,CanvasText);--mp-error:var(--mm-error,CanvasText);
    width:min(438px,calc(100vw - 24px));max-width:none;max-height:calc(100dvh - 24px);
    box-sizing:border-box;padding:0;margin:auto;overflow:auto;overscroll-behavior:contain;
    border-radius:20px;border:1px solid var(--mp-line);box-shadow:0 22px 74px #041c1933;
    background:var(--mp-bg);text-align:left;line-height:1.55;font-size:14px;white-space:normal;
    --mp-pad:clamp(16px,4.6vw,24px)
   }
   .mm-pilot::backdrop{background:#071b1c70}
   .mm-pilot :is(h2,p,dl,dd,dt){margin:0}
   .mm-pilot .mp-body{padding:var(--mp-pad) var(--mp-pad) 0}
   .mm-pilot :is(.mp-header,.mp-row,.mp-actions){display:flex;align-items:center;gap:12px}
   .mm-pilot .mp-header h2{color:var(--mp-fg);font-size:19px;font-weight:650;line-height:1.4}
   .mm-pilot .mp-mark,.mm-pilot .mp-close{display:grid;place-items:center;width:36px;height:36px;border-radius:11px;flex:none}
   .mm-pilot .mp-mark{background:var(--dsw-specific-sidebar-nav-item-active,Canvas)}
   .mm-pilot .mp-close{margin-left:auto;color:var(--mp-sub)}
   .mm-pilot .mp-summary{margin:18px 0 6px;padding:16px 18px;background:var(--dsw-alias-bg-layer-2,Canvas);border-radius:14px;
    border:1px solid var(--mp-line);font-variant-numeric:tabular-nums}
   .mm-pilot .mp-summary[data-on]{background:color-mix(in srgb,var(--mp-accent) 6%,var(--mp-bg));
    border-color:color-mix(in srgb,var(--mp-accent) 21%,var(--mp-bg))}
   .mm-pilot .mp-summary strong{display:block;font-size:20px;line-height:1.42;margin:10px 0 3px;font-weight:620;overflow-wrap:anywhere}
   .mm-pilot .mp-row{justify-content:space-between;flex-wrap:wrap;gap:4px 10px}
   .mm-pilot .mp-row,.mm-pilot .mp-note,.mm-pilot .mp-progress,.mm-pilot .mp-help{font-size:13px;color:var(--mp-sub)}
   .mm-pilot .mp-state{display:inline-flex;align-items:center;gap:7px;font-weight:550}
   .mm-pilot .mp-state:before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor}
   .mm-pilot [data-on] .mp-state{color:var(--mp-accent)}
   .mm-pilot dl .mp-row{padding:12px 1px;border-bottom:1px solid var(--mp-line)}
   .mm-pilot dd{max-width:70%;text-align:right;overflow-wrap:anywhere;font-weight:550;color:var(--mp-fg)}
   .mm-pilot .mp-help{margin:14px 0 0;overflow-wrap:anywhere}
   .mm-pilot details{margin-top:7px;color:var(--mp-sub);font-size:13px}
   .mm-pilot summary{color:var(--mp-accent);cursor:pointer;width:fit-content}
   .mm-pilot summary:focus-visible{outline:2px solid var(--mm-accent,Highlight);outline-offset:2px}
   .mm-pilot details p{margin-top:8px}
   .mm-pilot .mp-actions{position:sticky;bottom:0;padding:18px var(--mp-pad) var(--mp-pad);background:var(--mp-bg)}
   .mm-pilot .mp-actions button{font-family:inherit;min-width:0;flex:1;height:41px;border-color:var(--mp-line)}
   .mm-pilot button:disabled{opacity:.52;cursor:default}
   .mm-pilot button.mp-toggle:enabled{background:var(--mp-accent);color:var(--mm-on-accent,ButtonText);border-color:transparent}
   .mm-pilot button.mp-toggle:enabled:hover{background:var(--mm-accent-hover,ButtonFace)}
   .mm-pilot button.mp-stop:enabled{color:var(--mp-error);border-color:color-mix(in srgb,var(--mp-error) 46%,var(--mp-bg))}
   .mm-pilot button.mp-stop:enabled:hover{background:var(--mm-error-bg,ButtonFace)}
   @media (max-width:355px),(max-height:490px){
    .mm-pilot .mp-actions{gap:8px;padding-block:12px}
    .mm-pilot .mp-summary{margin-top:12px;padding:12px}
    .mm-pilot dl .mp-row{padding-block:9px}
   }
   @media (forced-colors:active){
    .mm-pilot .mp-actions button,.mm-pilot .mp-summary[data-on]{border:1px solid ButtonText!important}
    .mm-pilot button:disabled{opacity:1;color:GrayText}
   }
  `;
  const pilotTools=new Map([
   ['pilot_list_windows','等待本人选择窗口'],['pilot_bind_window','正在绑定所选窗口'],
   ['pilot_inspect_ui','读取界面控件'],['pilot_capture','查看窗口画面'],
   ['pilot_act_batch','执行窗口操作'],['pilot_highlight','标记目标位置'],
   ['pilot_status','检查本机状态'],['pilot_stop','停止操控'],
  ]);
  const pilotResults=new Map([
   ['idle','暂无记录'],['running','进行中'],['done','已完成'],
   ['stopped','已停止'],['interrupted','已中断'],['failed','执行失败'],
  ]);
  // Project only the public readiness fields. Never render raw errors, titles,
  // tool arguments or unknown tool identifiers from a different host version.
  function pilotStatus(value){
   const flag=k=>typeof value?.[k]==='boolean';
   const count=k=>Number.isSafeInteger(value?.[k]) && value[k]>=0;
   if(!['ready','engine_running','stopping','paused','busy'].every(flag)
      || !['resumed','stopFailed'].every(k=>value[k]===undefined||flag(k))
      || !['completed','boundCount','remainingSeconds'].every(count)
      || !pilotResults.has(value.last))throw Error('INVALID_PILOT_STATUS');
   const {ready,stopping,resumed,stopFailed}=value;
   if(!ready && !stopping && !stopFailed)return {ready:false,stopping:false,engine_running:value.engine_running};
   const {engine_running,paused,busy,completed,boundCount,remainingSeconds,last}=value;
   const app=boundCount && typeof value.app==='string' && /^[\p{L}\p{N}_. ()+-]{1,48}$/u.test(value.app)
     ?value.app.trim():'';
   return {ready,stopping,resumed,stopFailed,engine_running,paused,busy,completed,boundCount,app,remainingSeconds,last,
    step:pilotTools.get(value.tool)||'执行当前步骤'};
  }
  function watchPilot(update){
   let current,timer,closed=false,pending='',status=null;
   async function send(action=''){
    if(closed || (action && !['pause','resume','stop'].includes(action))
       || (pending && (pending==='stop'||action!=='stop')))return;
    clearTimeout(timer);
    current?.abort();
    const request=current=new AbortController();
    pending=action;
    if(action)update({status,pending,notice:''});
    timer=setTimeout(()=>request.abort(),5000);
    try{
     const response=await fetch('/api/maimi/plugins/desktop-pilot-'+(action?'control':'readiness'),{
      method:'POST',mode:'same-origin',credentials:'same-origin',cache:'no-store',redirect:'error',signal:request.signal,
      ...(action?{headers:{'X-Maimi-Pilot':'1','Content-Type':'application/json'},body:JSON.stringify({action})}:{}),
     });
     if(!response.ok)throw Error('PILOT_UNAVAILABLE');
     const next=pilotStatus(await response.json());
     if(closed || current!==request)return;
     request.signal.throwIfAborted();
     // Older hosts lack a persistent resume flag. Acknowledge only our
     // own resume while the same idle state is visible in this open panel.
     if(next.resumed===undefined && next.ready && !next.busy && !next.engine_running && !next.paused &&
        ['idle','interrupted'].includes(next.last)){
      next.resumed=action==='resume'||(!action&&status?.resumed===true);
     }
     status=next;
     update({status});
    }catch{
     if(closed || current!==request)return;
     status=null;
     update({error:true,notice:action?'操作结果未确认，请先核对本机窗口。':''});
    }finally{
     if(!closed && current===request){
      current=null;pending='';clearTimeout(timer);
      // Only poll readiness. Never retry a control request.
      timer=setTimeout(()=>send(),status?1200:3000);
     }
    }
   }
   send();
   return {send,close(){closed=true;clearTimeout(timer);current?.abort();}};
  }
  const monitorIcon='M4 4h16a1.5 1.5 0 0 1 1.5 1.5v9A1.5 1.5 0 0 1 20 16h-2M9 16H4a1.5 1.5 0 0 1-1.5-1.5v-9A1.5 1.5 0 0 1 4 4ZM12 10l8 4-4 1-1 4-3-9ZM11 16v4H7m4 0h2';
  function pilotIcon(path,size=17){
   return h('svg',{viewBox:'0 0 24 24',width:size,height:size,fill:'none',stroke:'currentColor',strokeWidth:1.75,
    strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true,focusable:false},h('path',{d:path}));
  }
  function PilotDialog({dismiss}){
   const dialog=useRef(null),connection=useRef(null);
   const [{status:s,pending,error,notice},update]=useState({});
   useEffect(()=>{
    const node=dialog.current;
    if(!node.open)node.showModal();
    const channel=connection.current=watchPilot(update);
    return ()=>channel.close();
   },[]);
   const close=()=>{connection.current?.close();dismiss();};
   const failedStop=s?.stopFailed && pending!=='stop';
   const stopping=s?.stopping||failedStop||pending==='stop';
   const active=!!(s?.engine_running||s?.paused||s?.busy||s?.boundCount);
   const available=s?.ready&&!stopping;
   const resumed=available&&s.resumed&&!active;
   const prior=available&&!s.engine_running&&!s.busy&&s.completed>0;
   const label=error?'连接中断':!s?'正在连接本机':failedStop?'停止未完成':stopping?'正在停止':
    !s.ready?'本机未就绪':'本机已就绪';
   const title=error?'暂时无法读取进度':!s?'正在检查状态':failedStop?'无法确认进程已退出':
    stopping?'正在释放窗口':!s.ready?'暂时无法操控':
    pending==='pause'?'正在暂停':pending==='resume'?'正在恢复':s.paused?'已暂停':
    resumed?'等待重新选择窗口':s.busy||s.last==='running'?s.step:s.last==='stopped'?'已停止':
    s.last==='interrupted'?'操作已中断':s.last==='failed'?'上一步未完成':active?'等待下一步':'等待任务';
   const help=error?(notice||'正在重新连接，请先核对本机窗口。'):
    failedStop?'请重试停止。如果仍无法确认，请退出麦米并核对本机窗口。':
    stopping?'请等待窗口释放后再操作。':
    s&&!s.ready?'请检查桌面助手是否可用，或联系管理员。':
    s?.paused?'已释放窗口，不会自动重试。继续后，请在原对话中说“继续”并重新选择窗口。':
    resumed?'请在原对话中说“继续”，再重新选择窗口。不会自动执行，请先核对上一步结果。':
    s?.last==='stopped'?'已停止，不会自动重试。再次操作前，请先核对窗口里的实际结果。':
    s?.last==='failed'&&active?'上一步未完成，本轮操控仍在继续。如需中止可点击立即停止。':
    s?.last==='interrupted'||s?.last==='failed'?'请先核对窗口里的实际结果，再回到原对话继续。':
    active?'这里显示本机正在进行的操控。关闭面板不会停止操控。':
    '直接在对话里说出任务，本机选定窗口后开始。';
   const windows=!available?'—':s.boundCount>1?s.boundCount+' 个窗口'+(s.app?'（含 '+s.app+'）':''):
    s.boundCount===1?(s.app?s.app+' · ':'')+'1 个窗口':
    s.paused||resumed||s.last==='stopped'||prior?'已释放':
    s.engine_running&&s.remainingSeconds?'等待绑定':'尚未选择';
   const time=s?.remainingSeconds||0;
   const clock=Math.floor(time/60)+':'+String(time%60).padStart(2,'0');
   return h('dialog',{ref:dialog,className:'mm-pilot','aria-label':'桌面操控',onClose:close,
    onKeyDown:event=>event.stopPropagation()},
    h('div',{className:'mp-body'},
     h('div',{className:'mp-header'},
      h('span',{className:'mp-mark'},pilotIcon(monitorIcon,22)),
      h('div',null,h('h2',null,'桌面操控'),h('p',{className:'mp-note'},'仅操作你在本机选定的窗口')),
      h('button',{className:'mp-close',type:'button','aria-label':'关闭面板',title:'关闭面板（Esc）',
       onClick:()=>dialog.current.close()},pilotIcon('M6 6l12 12M18 6 6 18',19))),
     h('div',{className:'mp-summary','data-on':available?'':undefined},
      h('div',{className:'mp-row'},
       h('span',{className:'mp-state'},label),
       available && time>0 && h('span',{role:'timer'},'剩余 '+clock)),
      h('strong',{role:'status','aria-atomic':true},title),
      h('div',{className:'mp-progress'},available?(prior?'上轮':'本轮')+'已完成 '+s.completed+' 步':'进度暂不可用')),
     h('dl',null,
      h('div',{className:'mp-row'},h('dt',null,'已选窗口'),h('dd',null,windows)),
      h('div',{className:'mp-row'},h('dt',null,'最近结果'),h('dd',null,available?pilotResults.get(s.last):'—'))),
     h('p',{className:'mp-help'},help),
     h('details',null,h('summary',null,'哪些操作需要确认？'),
      h('p',null,'每轮最长 5 分钟，可选 1 至 3 个窗口。所选窗口内的普通操作会连续进行，移动鼠标或连按两次 Esc 可随时接管。截图以及提交、审批、删除、发送等高风险操作会单独弹窗确认。'))),
    h('div',{className:'mp-actions'},
     h('button',{type:'button',className:'mp-toggle',disabled:!available||!active||!!pending,
      onClick:()=>connection.current?.send(s.paused?'resume':'pause')},
      pilotIcon(s?.paused?'M7 4v16l13-8Z':'M8 5v14M16 5v14'),s?.paused?'继续':'暂停'),
     h('button',{type:'button',className:'mp-stop',disabled:!failedStop&&(!!stopping||(!active&&!error)),
      onClick:()=>connection.current?.send('stop')},pilotIcon('M5 5h14v14H5z'),failedStop?'重试停止':'立即停止')));
  }
  function PilotEntry({wide}){
   const [open,setOpen]=useState(false);
   return h('div',{style:{display:'contents'}},
    h('style',null,pilotStyle),
    h('button',{type:'button',className:'mm-pilot-entry','data-wide':wide?'':undefined,
     'aria-haspopup':'dialog','aria-label':'桌面操控','aria-expanded':open,title:'桌面操控',
     onClick:()=>setOpen(true)},pilotIcon(monitorIcon,19),wide&&'桌面操控'),
    open && h(PilotDialog,{dismiss:()=>setOpen(false)}));
  }
  const Brand=()=>null;
  return {inject:['slots'],apply(ctx){
   for(const [name,render] of [
    ['sidebar.brand.mark',Mark],['sidebar.brand.name',Brand],['conversation.hero.brand.mark',Hero],
   ])ctx.slots.inject(name,()=>ctx.slots.register({name},render));
   ctx.slots.inject('conversation.input.dock',()=>ctx.slots.register({
    name:'conversation.input.dock',id:'maimi-home-tasks',order:100,
   },HomeTasks));
   ctx.slots.inject('conversation.input.dock',()=>ctx.slots.register({
    name:'conversation.input.dock',id:'maimi-composer-status',order:101,
   },()=>h('div',{'data-maimi-status':'',role:'status','aria-atomic':true})));
   ctx.slots.inject('conversation.input.overlay',()=>ctx.slots.register({
    name:'conversation.input.overlay',id:'maimi-seasons',
   },Decoration));
   ctx.slots.inject('sidebar.footer.action',()=>ctx.slots.register({
    name:'sidebar.footer.action',id:'maimi-desktop-pilot',order:90,
   },PilotEntry));
   ctx.inject(['theme'],scope=>scope.slots.inject('sidebar.footer.action',()=>scope.slots.register({
    name:'sidebar.footer.action',id:'maimi-appearance',order:100,
    inject:()=>({setTheme:id=>scope.theme.setTheme(id)}),
   },AppearanceTools)));
   // The upstream layout projects the active session title plus a product
   // suffix. Observe only the title element and preserve the entire prefix.
   const title=document.head.querySelector('title');
   if(title)ctx.effect(()=>{
    function project() {
     const text=title.textContent || '',product='DeepSeek Harness';
     if(text===product || text.endsWith(' — '+product))
      title.textContent=text.slice(0,-product.length)+'麦格米特 MEGMEET';
    }
    const observer=new MutationObserver(project);
    observer.observe(title,{childList:true,characterData:true,subtree:true});
    project();return ()=>observer.disconnect();
   });
  }};
 }
});
