// Company-owned desktop slots. No inspection of messages, workspaces or personal models.
window.__ModuleLoader__.load({
 id:'@megmeet/dsh-native-desktop-ui',
 factory:require=>{
  const {createElement:h,useEffect,useRef}=require('react');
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
  function HomeTasks({input,inputActions}) {
   if(!input || !inputActions?.captureInsertion || !inputActions.insertText) return null;
   const filled=input.draft.length>0 || input.phase!=='plain';
   const compact=input.attachmentIds.length>0 || input.draft.length>96;
   function choose(event,prompt) {
    const seat=event.currentTarget.closest('[data-composer-seat]');
    if(filled || !seat?.closest('[data-conversation-variant="main"][data-content-phase="hero"]')) return;
    const editor=seat.querySelector('[data-composer-card] [data-composer-input][contenteditable="true"]');
    if(!editor) return;
    // The editor may already have received a paste or an IME commit since
    // this render. Reject a stale revision or a nonempty selection.
    const span=inputActions.captureInsertion();
    if(span.draftRev!==input.draftRev || span.start!==0 || span.end!==0) return;
    if(inputActions.insertText(prompt,span)) editor.focus({preventScroll:true});
   }
   return h('div',{'data-maimi-home-tasks':'','data-compact':compact?'':undefined,
    'data-writing':filled?'':undefined,'aria-hidden':filled||undefined},
    !filled && h('div',{className:'mm-home-list',role:'group','aria-label':'常用办公任务'},
     ...tasks.map(([id,label,prompt,icon])=>h('button',{key:id,type:'button','data-maimi-task':id,
      title:'填入“'+label+'”模板，可修改后发送',onClick:event=>choose(event,prompt)},
      h('svg',{viewBox:'0 0 24 24',width:17,height:17,fill:'none',stroke:'currentColor',
       strokeWidth:1.7,strokeLinecap:'round',strokeLinejoin:'round','aria-hidden':true,focusable:false},
       h('path',{d:icon})),label))));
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
