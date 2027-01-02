(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  function el(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function button(name, fn, cls) {
    const b = el("button", name, cls);
    b.type = "button";
    b.onclick = fn;
    return b;
  }
  function input(type, value = "") {
    const node = el("input");
    node.type = type;
    node.value = value;
    return node;
  }
  function field(label, node) {
    const box = el("label", undefined, "field");
    box.append(el("span",label), node);
    return box;
  }
  function line(...items) {
    const row = el("div", undefined, "line");
    row.append(...items);
    return row;
  }
  function options(select, values, previous = "") {
    const f = document.createDocumentFragment();
    for (const [value,label] of values) f.append(new Option(label, value));
    select.replaceChildren(f);
    select.value = previous;
    if (select.selectedIndex < 0) select.selectedIndex = 0;
  }
  function number(n) { return n.toLocaleString("zh-CN"); }
  function letters(index) {
    let result = "";
    for (let n = index+1; n > 0; n = Math.floor((n-1)/26)) result = String.fromCharCode(65+(n-1)%26)+result;
    return result;
  }
  const columnLabel = i => letters(i)+" · "+(board.headers[i] || "未命名");
  const mayEdit = i => board.me.manager || (board.me.edit && i >= 10);
  const metrics = [["all","物料总数"],["risk","高风险"],["open","未结案"],["closed","已结案"],
    ["today","今日新增"],["todo","待跟进"],["overdue","已逾期"]];
  const riskColumns = [0,1,2,4,5,6,7,8,29,30,31,78];
  let board, pending, active = "all", displayed = null, writing = false, dirty = false;
  let lastQuery = {}, epoch = 0;
  const widths = new Map();
  const viewport = $("viewport"), dialog = $("modal");
  const tell = (id,message="",error=false) => {
    $(id).textContent = message;
    $(id).classList.toggle("error",error);
  };
  function gate(code, text) {
    epoch++;
    pending?.abort();
    pending = null;
    $("desk").removeAttribute("aria-busy");
    $("grid").inert = false;
    tell("notice");
    board = undefined;
    dirty = false;
    dialog.close();
    $("body").replaceChildren();
    $("foot").replaceChildren();
    $("gate").hidden = false;
    $("desk").hidden = $("actions").hidden = true;
    $("gate-title").textContent = code === 401 ? "请先登录公司账号" :
      code === 403 ? "当前账号没有访问权限" : "暂时无法打开看板";
    $("gate-copy").textContent = text;
    $("login").hidden = code !== 401;
    $("retry").hidden = code === 401;
    for (const id of ["grid","metrics","announcement","who","owner","risk","column"]) $(id).replaceChildren();
    $("q").value = "";
  }
  $("retry").onclick = () => location.reload();
  window.addEventListener("pageshow", e => { if (e.persisted) location.reload(); });
  window.addEventListener("beforeunload", e => {
    if (dirty || writing) { e.preventDefault(); e.returnValue = true; }
  });
  async function api(path, data, signal) {
    const intake = path.startsWith("intake/"), posting = data !== undefined;
    const opts = {cache:"no-store",credentials:"same-origin",mode:"same-origin",redirect:"error",
      signal:signal || AbortSignal.timeout(/^intake\/(finish|check)\//.test(path)?300000:60000)};
    if (posting) {
      opts.method = "POST";
      opts.headers = {"X-Maimi-Materials":"1"};
      if (intake && data instanceof Blob) {
        opts.headers["Content-Type"] = "application/octet-stream";
        opts.body = data;
      } else if (data !== null) {
        opts.headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(data);
        if (new Blob([opts.body]).size > 512*1024) throw Error("修改内容较多，请分批保存。");
      }
    }
    let response;
    try { response = await fetch("./api/"+path,opts); }
    catch {
      throw Error(posting ? "未收到保存结果，请先刷新核对，避免重复提交。" : "连接超时或网络异常，请重试。");
    }
    const result = await response.json().catch(()=>null);
    if (signal?.aborted) throw Error("已取消查询");
    if (!response.ok) {
      const message = typeof result?.detail === "string" ? result.detail : "操作未完成，请稍后重试。";
      if (response.status === 401 || response.status === 403 || (response.status === 409 && !posting)) {
        gate(response.status,response.status === 401 ? "登录公司账号后可打开物料总表。" : message);
      }
      throw Error(response.status === 409 && !intake ? "数据已更新。请保留需要的修改，关闭后刷新再操作。" : message);
    }
    if (!result || (posting && !intake && result.ok !== true)) throw Error("未能确认结果，请刷新后核对。");
    return result;
  }
  // Only explicit phrases translate into filters. Other input remains full text.
  function interpret() {
    const raw = $("q").value.trim();
    const phrase = raw.replace(/[？?。！!\s]/g,"").replace(/^(请)?(帮我)?(筛选出?|查询|看看|查看|查一下|找出|列出|显示)?(所有|全部)?/,"");
    const code = raw.match(/^(?:请)?(?:帮我)?(?:查一下|查询|查找|指定|查看|搜索)?\s*物料(?:编码|编号|号)?(?:为|是|[：:=\s])\s*(.+)$/);
    if (/^(高风险(的|且|且为)?非阻容|非阻容(的|且|且为)?高风险)(类|性)?(的)?(物料|器件|元件|料)?$/.test(phrase)) {
      $("q").value = "";
      $("high").checked = $("exclude").checked = true;
    } else if (/^(今日|今天)新增(的)?(物料|记录|器件|项目)?$/.test(phrase)) {
      $("q").value = "";
      active = "today";
    } else if (/^高风险(的)?(物料|器件|元件|料)?$/.test(phrase)) {
      $("q").value = "";
      $("high").checked = true;
    } else if (code && code[1].trim()) {
      $("column").value = "1";
      $("q").value = code[1].trim();
    }
  }
  function query() {
    const values = {filter:active, size:$("size").value};
    for (const key of ["q","risk","owner","column"]) if ($(key).value) values[key] = $(key).value;
    if ($("high").checked) values.high = 1;
    if ($("exclude").checked) values.excludePassive = 1;
    return values;
  }
  function reset() {
    $("search").reset();
    $("q").value = $("column").value = $("risk").value = $("owner").value = "";
    active = "all";
  }
  async function load(page=1, criteria=query(), preserve=false, success="") {
    const id = ++epoch;
    pending?.abort();
    const request = pending = new AbortController();
    const timeout = setTimeout(()=>request.abort(),60000);
    tell("notice","正在加载物料…");
    $("desk").setAttribute("aria-busy","true");
    $("grid").inert = true;
    try {
      const result = await api("board?"+new URLSearchParams({...criteria,page}),undefined,request.signal);
      if (epoch !== id) return;
      if (!result.me || !Array.isArray(result.rows) || !Array.isArray(result.headers)) throw Error("看板数据不完整，请刷新。");
      if (result.me.read && !result.rows.length && page > 1 && result.total <= (page-1)*result.size) {
        return load(Math.max(1,Math.ceil(result.total/result.size)),criteria,preserve,success);
      }
      if (board && result.me.user !== board.me.user) return location.reload();
      board = result;
      lastQuery = criteria;
      active = criteria.filter;
      paint(preserve);
      tell("notice",success);
    } catch(e) {
      if (epoch !== id) return;
      if (!board) gate(0,e.message);
      else tell("notice",(success ? "已提交，请刷新确认最新内容。" : e.message)+" 当前仍显示上次结果。",true);
    } finally {
      clearTimeout(timeout);
      if (epoch === id) {
        pending = null;
        $("grid").inert = false;
        $("desk").removeAttribute("aria-busy");
      }
    }
  }
  function metric(key) {
    active = key;
    load();
  }
  $("search").onsubmit = e => {e.preventDefault();interpret();load()};
  $("passives").onclick = () => {reset();$("high").checked = $("exclude").checked = true;load()};
  $("today").onclick = () => {reset();metric("today")};
  $("material").onclick = () => {$("column").value = "1";$("q").focus();$("q").select()};
  $("clear").onclick = () => {reset();load()};
  $("refresh").onclick = () => load(board.page,lastQuery,true);
  $("size").onchange = () => load(1,{...lastQuery,size:$("size").value});
  $("prev").onclick = () => load(board.page-1,lastQuery);
  $("next").onclick = () => load(board.page+1,lastQuery);
  $("page").onkeydown = e => {
    if (e.key === "Enter" && e.target.reportValidity() && e.target.value) load(Number(e.target.value),lastQuery);
  };
  function paint(preserve) {
    const {me,headers,stats} = board;
    $("gate").hidden = me.read;
    $("desk").hidden = !me.read;
    $("actions").hidden = false;
    $("who").textContent = me.user+" · "+(me.manager?"看板负责人":me.edit?"可编辑 K 列起":me.read?"只读":"已停用");
    $("permissions").hidden = !me.admin;
    $("intake").hidden = !me.read || !(me.manager || me.admin);
    $("settings").hidden = $("add").hidden = !me.manager || !me.read;
    $("files").hidden = !me.attachments || !me.read;
    if (!me.read) {
      $("gate-title").textContent = "当前账号没有看板访问权限";
      $("gate-copy").textContent = "如需查看，请联系权限管理员。";
      $("login").hidden = true;
      $("retry").hidden = false;
      for (const id of ["grid","metrics","announcement","owner","risk","column"]) $(id).replaceChildren();
      return;
    }
    $("announcement").hidden = !board.announcement;
    $("announcement").textContent = board.announcement || "";
    $("metrics").replaceChildren(...metrics.map(([key,label])=>{
      const b = button("",()=>metric(key),"metric");
      b.dataset.filter = key;
      b.setAttribute("aria-pressed",String(active === key));
      b.append(el("span",label),el("strong",number(stats[key==="all"?"total":key])));
      return b;
    }));
    options($("column"),[["","全部列"],...headers.map((_,i)=>[i,columnLabel(i)])],lastQuery.column);
    for (const key of ["owner","risk"]) {
      const values = key === "owner" ? board.owners : board.risks;
      options($(key),[["",key==="owner"?"全部 CE 责任人":"全部风险等级"],...values.map(v=>[v,v])],lastQuery[key]);
    }
    $("q").value = lastQuery.q || "";
    $("high").checked = !!lastQuery.high;
    $("exclude").checked = !!lastQuery.excludePassive;
    $("size").value = String(board.size);
    const pages = Math.max(1,Math.ceil(board.total/board.size));
    $("page").value = board.page;
    $("page").max = pages;
    $("pages").textContent = " / "+number(pages)+" 页";
    $("prev").disabled = board.page <= 1;
    $("next").disabled = board.page >= pages;
    $("guide").textContent = "点行首查看详情，拖动列边缘调宽。"+
      (me.manager ? "双击单元格编辑。" : me.edit ? "A–J 列只读，双击 K 列起的单元格编辑。" : "当前为只读模式。")+
      (active==="today"?" 今日新增仅统计带创建日期的记录。":"");
    grid(preserve);
  }
  const width = i => widths.get(i) || (i===0?84:[4,30,31].includes(i)?280:[2,5].includes(i)?202:158);
  const clamp = n => Math.min(640,Math.max(84,n));
  function grid(keep=false) {
    const table = $("grid"), group = el("colgroup"), head = el("thead"), body = el("tbody");
    const columns = displayed || board.headers.map((_,i)=>i);
    const left = keep ? viewport.scrollLeft : 0;
    const top = keep ? viewport.scrollTop : 0;
    const totalWidth = () => table.setAttribute("width", 70 + columns.reduce((n,i)=>n+width(i),0));
    totalWidth();
    const labels = head.insertRow();
    group.append(el("col"));
    group.firstChild.setAttribute("width",70);
    const action = el("th","详情","pinned");
    action.scope = "col";
    labels.append(action);
    for (const i of columns) {
      const col = el("col"), cell = el("th");
      col.setAttribute("width",width(i));
      group.append(col);
      cell.scope = "col";
      cell.title = columnLabel(i);
      cell.append(el("small",letters(i)),el("span",board.headers[i]||"未命名"));
      const resize = el("span",undefined,"resize");
      resize.tabIndex = 0;
      resize.title = "拖动调宽，双击恢复默认宽度";
      for (const [key,val] of Object.entries({role:"separator","aria-orientation":"vertical",
        "aria-label":"调整 "+columnLabel(i)+" 列宽","aria-valuemin":84,"aria-valuemax":640,"aria-valuenow":width(i)})) resize.setAttribute(key,val);
      const setWidth = n => {
        if (n===null) widths.delete(i);
        else widths.set(i,clamp(Math.round(n)));
        resize.setAttribute("aria-valuenow",width(i));
        col.setAttribute("width",width(i));
        totalWidth();
      };
      resize.onpointerdown = start => {
        if (start.button!==0) return;
        start.preventDefault();
        const size = width(i);
        resize.setPointerCapture(start.pointerId);
        resize.onpointermove = move => setWidth(size+move.clientX-start.clientX);
        resize.onlostpointercapture = () => {resize.onpointermove=null};
      };
      resize.ondblclick = () => setWidth(null);
      resize.onkeydown = e => {
        if (!["ArrowLeft","ArrowRight","Home"].includes(e.key)) return;
        e.preventDefault();
        setWidth(e.key==="Home"?null:width(i)+(e.key==="ArrowLeft"?-16:16));
      };
      cell.append(resize);
      labels.append(cell);
    }
    const risks = displayed === riskColumns;
    $("view").textContent = risks ? "完整总表" : "风险视图";
    $("view").setAttribute("aria-pressed",String(risks));
    $("table-title").textContent = risks?"风险视图":displayed?"自选列":"物料总表";
    $("match").textContent = number(board.total)+" 条 · "+columns.length+" / "+board.headers.length+" 列";
    $("blank").hidden = !!board.rows.length;
    for (const row of board.rows) {
      const tr = body.insertRow();
      tr.dataset.row = row.id;
      if (row.overdue) tr.className = "alert";
      const first = el("th",undefined,"pinned");
      first.scope = "row";
      const open = button("查看",()=>openRow(row));
      open.title = "查看第 "+row.id+" 行"+(row.overdue?" · 已逾期":"");
      open.setAttribute("aria-label",open.title);
      first.append(open);
      tr.append(first);
      for (const i of columns) {
        const cell = tr.insertCell(), text = row.values[i] || "";
        cell.dataset.col = i;
        cell.title = text;
        cell.append(el("span",text));
        if (i===29 && row.risk) cell.className = "risk";
        if (i===78 && row.closed) cell.className = "closed";
        if (mayEdit(i)) cell.setAttribute("tabindex","0");
      }
    }
    table.replaceChildren(group,head,body);
    viewport.scrollTo(left,top);
  }
  function editCell(event) {
    const cell = event.target.closest("td[data-col]");
    if (!cell || pending) return;
    const row = board.rows.find(row=>row.id===Number(cell.parentNode.dataset.row));
    if (row) openRow(row,Number(cell.dataset.col));
  }
  $("grid").ondblclick = editCell;
  $("grid").onkeydown = e => { if (e.key==="Enter") editCell(e); };
  $("view").onclick = () => {displayed = displayed===riskColumns ? null:riskColumns;grid()};
  function dismiss(force=false) {
    if (!force && (writing || (dirty && !confirm("放弃尚未保存的修改？")))) return;
    dirty = false;
    dialog.close();
    $("body").replaceChildren();
    $("foot").replaceChildren();
  }
  dialog.oncancel = e => {e.preventDefault();dismiss()};
  $("dismiss").onclick = () => dismiss();
  function panel(title,saveLabel,save) {
    if (pending || !board || writing) return false;
    dirty = false;
    $("title").textContent = title;
    tell("feedback");
    const content = $("body");
    content.replaceChildren();
    content.oninput = null;
    $("foot").replaceChildren(button("关闭",()=>dismiss()));
    if (save) $("foot").append(button(saveLabel,async ()=>{
      if (writing) return;
      writing = true;
      $("foot").inert = content.inert = true;
      tell("feedback","正在处理…");
      try { await save(); }
      catch(e) { tell("feedback",e.message,true); }
      finally { writing=false; $("foot").inert = content.inert = false; }
    },"solid"));
    dialog.showModal();
    return true;
  }
  async function commit(path,data,message) {
    await api(path,data);
    dismiss(true);
    await load(board.page,lastQuery,true,message);
  }
  function searchField(placeholder,fn) {
    const box = input("search");
    box.placeholder = placeholder;
    box.setAttribute("aria-label",placeholder);
    box.oninput = () => fn(box.value.trim().toLowerCase());
    return box;
  }
  function filterFields(container,key) {
    let found = false;
    for (const item of container.children) {
      item.hidden = !item.dataset.key.includes(key);
      if (!item.hidden) found = true;
    }
    tell("feedback",found?"":"没有匹配的列。");
  }
  function textBox(value,limit) {
    const box = el("textarea");
    box.value = value;
    box.maxLength = limit;
    box.oninput = ()=>{dirty=true};
    return box;
  }
  $("columns").onclick = () => {
    const list = el("div",undefined,"list"), checks = [], sizes = [];
    if (!panel("选择列与列宽","应用",()=>{
      const selected = checks.flatMap((box,i)=>box.checked?[i]:[]);
      if (!selected.length) throw Error("请至少选择一列。");
      for (const box of sizes) if (!box.checkValidity()) throw Error("列宽应在 84 至 640 像素之间。");
      sizes.forEach((box,i)=>widths.set(i,Number(box.value)));
      displayed = selected.length===board.headers.length ? null:selected;
      grid();
      dismiss(true);
    })) return;
    const search = searchField("搜索列名或列号",key=>filterFields(list,key));
    const select = value => checks.forEach((box,i)=>{if (!list.children[i].hidden) box.checked=value});
    $("body").append(line(search,button("全选",()=>select(true)),button("取消选择",()=>select(false)),
      button("恢复列宽",()=>sizes.forEach((box,i)=>{const prior=widths.get(i);widths.delete(i);box.value=width(i);if(prior)widths.set(i,prior)}))),
      el("p","列宽单位为像素。全选和取消选择只影响当前搜索到的列。","subtle"),list);
    board.headers.forEach((_,i)=>{
      const check = input("checkbox"), size = input("number",width(i));
      size.min = 84; size.max = 640; size.required = true;
      size.setAttribute("aria-label",columnLabel(i)+" 列宽");
      check.checked = !displayed || displayed.includes(i);
      checks.push(check);sizes.push(size);
      const label = el("label");
      label.append(check,el("span",columnLabel(i)));
      const item = line(label,size);
      item.classList.add("item");item.dataset.key=columnLabel(i).toLowerCase();list.append(item);
    });
    search.focus();
  };
  function fileLink(file) {
    const link = el("a","下载","link");
    link.href = "./api/download/"+encodeURIComponent(file.id);
    link.setAttribute("aria-label","下载 "+file.name);
    link.download = "";
    const info = el("div",undefined,"name");
    const size = file.size>=1048576 ? (file.size/1048576).toFixed(2)+" MiB" : Math.ceil(file.size/1024)+" KiB";
    const related = file.rows?.length ? " · 关联 "+file.rows.length+" 条物料":"";
    info.append(el("span",file.name),el("small",size+related));
    if (file.protected) info.append(el("small","企业保护原件，下载后请用已授权的公司终端打开。"));
    const item = line(info,link);item.classList.add("item");return item;
  }
  const stage = row => ({mid:"进度过半",due:"今日到期",overdue:"已逾期"})[row.reminderStage]||"";
  function openRow(row,cell) {
    const single = cell !== undefined, creating = !row;
    const fields = new Map();
    const manager = board.me.manager, editable = single ? mayEdit(cell) : manager || board.me.edit;
    const due = input("date",row?.due||""), note = textBox(row?.reminder||"",500);
    const title = creating?"新增物料":single?columnLabel(cell):"物料详情";
    if (!panel(title,creating?"新增物料":"保存修改",editable ? async ()=>{
      const changes = {};
      for (const [i,field] of fields) {
        if (!field.readOnly && field.value!==(row?.values[i]||"").replace(/\r\n?/g,"\n")) changes[i]=field.value;
      }
      if (creating && !fields.get(1).value.trim()) throw Error("请填写 B 列物料编码。");
      const body = {revision:row?.revision??board.revision, changes};
      if (!creating) body.id = row.id;
      if (manager && !single) {
        if (due.value!==(row?.due||"")) body.due=due.value;
        if (note.value!==(row?.reminder||"").replace(/\r\n?/g,"\n")) body.reminder=note.value;
      }
      if (!Object.keys(changes).length && body.due===undefined && body.reminder===undefined) throw Error("没有需要保存的修改。");
      await commit("row",body,creating?"已新增物料。若未显示，请检查当前筛选条件。":"已保存物料修改。");
    }:null)) return;
    const content = $("body");
    if (row) {
      const summary = ["第 "+row.id+" 行",row.values[1],row.values[2],stage(row)].filter(Boolean);
      content.append(el("p",summary.join(" · "),"subtle"));
      if (!single && board.me.attachments && row.files?.length) {
        const files = el("div",undefined,"list");
        files.append(...row.files.map(fileLink));
        content.append(el("h3","关联附件"),files);
      }
    }
    if (!single && manager) {
      due.oninput = ()=>{dirty=true};
      const tasks = el("div",undefined,"fields");
      tasks.append(field("截止日期",due),field("跟进提醒",note));
      content.append(tasks);
    } else if (!single && row && (row.due || row.reminder)) {
      content.append(el("p",[row.due && "截止 "+row.due,row.reminder].filter(Boolean).join(" · ")));
    }
    if (!editable) content.append(el("p","当前内容只读。","subtle"));
    const box = el("div",undefined,single?"":"fields");
    if (!single) content.append(searchField("搜索列号或字段名",key=>filterFields(box,key)));
    for (const i of single?[cell]:board.headers.keys()) {
      const node = textBox(row?.values[i]||"",4096);
      node.readOnly = !mayEdit(i);
      if (single) node.rows=10;
      fields.set(i,node);
      const title = columnLabel(i);
      const group = field(title+(creating&&i===1?"（必填）":node.readOnly?"（只读）":""),node);
      group.dataset.key=title.toLowerCase();box.append(group);
    }
    content.append(box);
    if (single) fields.get(cell).focus();
    if (creating) fields.get(1).focus();
  }
  $("add").onclick = ()=>openRow(null);
  $("settings").onclick = () => {
    const title = textBox(board.announcement,2000), names = [];
    if (!panel("看板设置","保存设置",async ()=>{
      const data = {revision:board.settingsRevision};
      if (title.value !== board.announcement.replace(/\r\n?/g,"\n")) data.announcement = title.value;
      if (names.some((box,i)=>box.value !== board.headers[i].replace(/\r\n?/g,"\n"))) data.headers = names.map(box=>box.value);
      if (!data.headers && data.announcement===undefined) throw Error("未修改公告或表头。");
      await commit("settings",data,"看板设置已更新。");
    })) return;
    const box = el("div",undefined,"fields");
    board.headers.forEach((name,i)=>{
      const node = textBox(name,200);
      names.push(node);
      const label = field(letters(i)+" 列",node);
      label.dataset.key=columnLabel(i).toLowerCase();
      box.append(label);
    });
    $("body").append(field("看板公告",title),el("h3","表头名称"),searchField("搜索列名或列号",key=>filterFields(box,key)),box);
  };
  $("files").onclick = () => {
    if (!board.me.attachments || !panel("附件目录")) return;
    let version = 0;
    const list = el("div",undefined,"list"), pages = el("span","","subtle");
    const box = searchField("搜索附件名",()=>{});
    box.maxLength=200;
    let page=1;
    const prev = button("上一页",()=>get(page-1)),next=button("下一页",()=>get(page+1));
    async function get(n) {
      const id = ++version;
      prev.disabled=next.disabled=true;
      tell("feedback","正在读取附件目录…");
      try {
        const data = await api("files?"+new URLSearchParams({page:n,size:20,q:box.value.trim()}));
        if (id!==version || !box.isConnected) return;
        list.replaceChildren(...data.files.map(fileLink));
        page=data.page;
        pages.textContent = number(data.total)+" 份附件 · 第 "+page+" / "+Math.max(1,Math.ceil(data.total/data.size))+" 页";
        prev.disabled=page<=1;
        next.disabled=page*data.size>=data.total;
        tell("feedback");
        $("body").scrollTop=0;
      } catch(e) { if (id===version && box.isConnected) tell("feedback",e.message,true); }
    }
    box.onkeydown=e=>{if(e.key==="Enter")get(1)};
    $("body").append(line(box,button("查询",()=>get(1),"solid")),line(prev,pages,next),list);
    box.focus();
    get(1);
  };

  function select(pairs) {
    const node = el("select");options(node,pairs);return node;
  }
  $("permissions").onclick = async () => {
    if (!board?.me.admin) return;
    const roleNames = {inherit:"默认编辑",read:"只读",edit:"可编辑 K 列起"};
    const actions = {set:"新增或修改",disable:"停用",restore:"恢复",remove:"删除特例"};
    const target = textBox("",5000);
    target.rows=2;
    target.placeholder = "一次最多 200 个工号，可用换行、空格或逗号分隔";
    const action = select(Object.entries(actions));
    const role = select([["","保持不变"],...Object.entries(roleNames)]);
    const files = select([["","保持不变"],["yes","允许查看和下载"],["no","无附件权限"]]);
    const count = el("p","","subtle"), help = el("p","","subtle");
    const list = el("div",undefined,"list");
    const targetIds = () => [...new Set(target.value.trim().toUpperCase().split(/[\s,，、;；]+/).filter(Boolean))];
    const selection = new Set();
    let data;
    const sync = () => {
      const users = targetIds();
      count.textContent = "已填写 "+users.length+" 个不同工号";
      for (const check of selection) check.checked=users.includes(check.value);
    };
    function guide() {
      const set = action.value==="set";
      role.disabled = files.disabled = !set;
      help.textContent = {
        set:"可设置看板和附件权限。未单独设置的员工默认可编辑 K 列起，不可查看附件。已停用账号需单独恢复。",
        disable:"停用期间不能访问总表和附件，原有授权保留。",
        restore:"恢复停用前的权限。无特例时按默认权限处理。",
        remove:"删除特例会恢复默认编辑权限，同时撤销该工号的附件权限。如需禁止访问，请选择停用。"
      }[action.value];
    }
    async function apply() {
      if (!data) throw Error("权限列表尚未加载，请稍后再试。");
      const users = targetIds();
      if (!users.length || users.length>200 || users.some(id=>!/^M\d{8}$/.test(id))) throw Error("请填写 1 至 200 个有效工号，格式为 M 加八位数字。");
      const body = {users,revision:data.revision,action:action.value};
      const changes = [];
      if (body.action==="set") {
        if (role.value) {
          body.role=role.value;
          changes.push(roleNames[role.value]);
        }
        if (files.value) {
          body.attachments=files.value==="yes";
          changes.push(body.attachments?"允许附件":"撤销附件");
        }
        if (!changes.length) throw Error("请选择要调整的看板或附件权限。");
      }
      const detail = changes.length?changes.join("，"):help.textContent;
      if (!confirm("确认对 "+users.length+" 个工号执行“"+actions[body.action]+"”？\n"+detail)) {tell("feedback");return}
      await commit("access",body,"已更新 "+users.length+" 个工号的权限。");
    }
    if (!panel("权限管理","应用权限",apply)) return;
    const search = searchField("在已设置的工号中查找",key=>{
      for (const item of list.children) item.hidden = !item.dataset.key.includes(key);
    });
    const actionFields = el("div",undefined,"fields");
    actionFields.append(field("看板权限",role),field("附件权限",files));
    action.onchange = guide;
    target.oninput=()=>{sync();dirty=!!target.value};
    for (const node of [action,role,files]) node.oninput=()=>{dirty=true};
    guide();sync();
    $("body").append(field("工号（单个或批量）",target),line(count,button("清空工号",()=>{target.value="";dirty=false;sync()})),
      field("操作",action),actionFields,help,el("h3","已设置的权限"),search,list);
    tell("feedback","正在读取权限列表…");
    try {
      data = await api("access");
      if (!target.isConnected) return;
      for (const entry of data.users) {
        const check = input("checkbox",entry.user);
        selection.add(check);
        check.onchange = () => {
          const values = new Set(targetIds());
          if (check.checked) values.add(entry.user); else values.delete(entry.user);
          target.value=[...values].join("\n");
          dirty=!!target.value;
          sync();
        };
        const label=el("label");
        label.append(check,el("span",entry.user));
        const item=line(label,el("small",[entry.disabled?"已停用":"正常",roleNames[entry.role],
          entry.attachments?"已授权附件":"无附件权限"].join(" · ")));
        item.dataset.key=entry.user.toLowerCase();
        item.classList.add("item");list.append(item);
      }
      sync();tell("feedback");
    } catch(e) { if (target.isConnected) tell("feedback",e.message,true); }
  };
  // One selected file at a time. A reopened panel resumes from the server's
  // confirmed offset after matching the original file's block signature.
  const intakeBlock = 524288;
  function intakeAllowed() {
    const me = board?.me;
    return me?.read && (me.manager || me.admin);
  }
  function intakeBytes(n) {
    const u = n >= 2**30 ? 3 : n >= 2**20 ? 2 : n >= 1024 ? 1 : 0;
    return Number((n / 1024**u).toFixed(2))+" "+["B","KiB","MiB","GiB"][u];
  }
  function intakeToken(value) {
    if (typeof value!=="string" || !/^[a-zA-Z0-9_-]+$/.test(value)) throw Error("文件标识无效，请刷新记录。");
    return value;
  }
  async function digest(bytes) {
    const hash = await crypto.subtle.digest("SHA-256",bytes);
    return Array.from(new Uint8Array(hash),n=>n.toString(16).padStart(2,"0")).join("");
  }
  const checks = {protected:"企业保护",recognized:"格式已识别",mixed:"包含多种状态",
    incomplete:"资料不完整",limited:"检查受限",unknown:"未识别"};
  function resultText(check) {
    if (!check) return "尚未检查";
    return [checks[check.status] || "未确认",check.message].filter(Boolean).join(" · ");
  }
  $("intake").onclick = () => {
    if (!intakeAllowed() || !panel("补交资料")) return;
    const box = $("intake-form").content.firstElementChild.cloneNode(true);
    $("body").append(box);
    const q = selector => box.querySelector(selector);
    const chooser = q("input"), drop = q(".drop"), go = q(".go"), pause = q(".pause");
    const stage = q(".phase"), meter = q("progress"), pick = q(".pick");
    const live = () => box.isConnected && intakeAllowed();
    const request = (path,data) => api("intake/"+path,data);
    let file, kind, signature, stopped = false, reading = false, pendingItems = [];
    function progress(label,done,total) {
      const pct = Math.floor(100*done/total);
      meter.value = pct;
      stage.textContent = label;
      q(".fraction").textContent = intakeBytes(done)+" / "+intakeBytes(total)+" · "+pct+"%";
    }
    function draw() {
      q(".transfer").hidden = !file;
      pick.disabled = writing;
      q(".reset").hidden = go.hidden = writing;
      q(".reload").disabled = writing || reading;
      go.disabled = reading;
      q(".incomplete").inert = q(".submissions").inert = writing || reading;
      $("dismiss").disabled = $("foot").firstChild.disabled = writing;
      if (!writing) pause.hidden = true;
    }
    function clearFile() {
      file = kind = signature = null;
      chooser.value = "";
      q(".transfer strong").textContent = "";
      go.textContent = "确认补交";
      draw();
    }
    function choose(files) {
      if (!live() || writing || !files.length) return;
      clearFile();
      if (files.length !== 1) return tell("feedback","每次只可选择一个文件。",true);
      const current = files[0];
      const ext = current.name.match(/\.(zip|pdf|xlsx)$/i)?.[1].toLowerCase();
      if (!ext || !current.size) return tell("feedback","请选一个非空的 ZIP、PDF 或 XLSX 文件。",true);
      const max = ext==="zip" ? 4*2**30 : 512*2**20;
      if (current.size > max) return tell("feedback","该类型上限为 "+intakeBytes(max)+"，请选择较小的文件。",true);
      file = current;
      kind = ext;
      tell("feedback");
      q(".transfer strong").textContent = current.name;
      const match = pendingItems.some(x=>x.name===file.name && x.size===file.size);
      go.textContent = match?"核对并续传":"确认补交";
      progress("等待确认",0,file.size);
      draw();
      go.focus();
    }
    pick.onclick = () => chooser.click();
    chooser.onchange = () => choose(Array.from(chooser.files));
    q(".reset").onclick = () => { clearFile();tell("feedback");pick.focus(); };
    drop.ondragover = e => {
      e.preventDefault();
      e.dataTransfer.dropEffect = writing?"none":"copy";
      if (!writing) drop.classList.add("drag");
    };
    drop.ondragleave = e => { if (!drop.contains(e.relatedTarget)) drop.classList.remove("drag"); };
    box.ondrop = e => {
      e.preventDefault();
      drop.classList.remove("drag");
      choose(e.dataTransfer.files);
    };
    async function catalog() {
      const data = await request("catalog");
      if (!live()) return;
      const pendingRows = document.createDocumentFragment(), stored = document.createDocumentFragment();
      pendingItems = data.pending;
      for (const item of pendingItems) {
        const name = el("div",undefined,"name");
        name.append(el("span",item.name),el("small","已接收 "+intakeBytes(item.offset)+" / "+intakeBytes(item.size)));
        const cancel = button("取消上传",()=>{
          if (!confirm("取消“"+item.name+"”的上传并清除其未完成分片？已提交的文件会保留。")) return;
          work(async()=>{
            const result = await request("cancel/"+intakeToken(item.upload),null);
            if (!result.cancelled) throw Error("未确认取消结果，请刷新核对。");
            if (file && item.name===file.name && item.size===file.size) clearFile();
            tell("feedback","已取消本次上传。");
          });
        });
        const row = line(name,button("选择原文件",()=>chooser.click()),cancel);
        row.classList.add("item");
        pendingRows.append(row);
      }
      for (const item of data.files) {
        if (!item.mine && !board.me.manager) continue;
        const id = intakeToken(item.id);
        const name = el("div",undefined,"name"), when = new Date(item.updated).toLocaleString("zh-CN",{hour12:false});
        name.append(el("span",item.name),el("small",[item.mine?"我提交的":"他人提交",intakeBytes(item.size),when].join(" · ")),
          el("small",resultText(item.check),"inspection"));
        const link = el("a","下载","link");
        link.download = "";
        link.href = "./api/intake/download/"+id;
        link.setAttribute("aria-label","下载 "+item.name);
        const inspect = button(item.check?"重新检查":"检查",()=>work(async()=>{
          tell("feedback","正在检查文件…");
          const result = await request("check/"+id,null);
          tell("feedback",resultText(result));
        }));
        const row = line(name,inspect,link);
        row.classList.add("item");
        stored.append(row);
      }
      q(".incomplete").replaceChildren(pendingRows);
      q(".submissions").replaceChildren(stored);
    }
    async function refresh(quiet=false) {
      if (reading || !live()) return;
      reading = true;
      draw();
      if (!quiet) tell("feedback","正在读取补交记录…");
      try {
        await catalog();
        if (live() && !quiet) tell("feedback");
      } catch(e) {
        if (live()) tell("feedback",(quiet?$("feedback").textContent+" ":"")+"记录刷新失败。"+e.message,true);
      } finally { reading=false; if (live()) draw(); }
    }
    q(".reload").onclick = ()=>refresh();
    async function work(task) {
      if (writing || reading || !live()) return;
      writing = true;
      tell("feedback");
      draw();
      try { await task(); }
      catch(e) {
        if (live()) tell("feedback",e instanceof DOMException?"无法读取本地文件，请重新选择原件。":e.message,true);
      } finally {
        writing = false;
        $("dismiss").disabled = false;
        if (live()) { draw(); await refresh(true); }
      }
    }
    pause.onclick = () => {
      stopped = true;
      pause.disabled = true;
      stage.textContent = "正在暂停…";
    };
    go.onclick = () => {
      if (!file || writing || reading || !live()) return;
      if (!window.crypto?.subtle) return tell("feedback","请在新版浏览器中通过 HTTPS 打开本页。",true);
      if (!confirm("确认补交“"+file.name+"”（"+intakeBytes(file.size)+"）？\n仅提交人和看板负责人可见，不会自动发布。已上传的相同分片可续传。")) return;
      work(async()=>{
        stopped = false;
        pause.hidden = pause.disabled = false;
        try {
          if (!signature) {
            const blocks = [];
            progress("核对本地文件",0,file.size);
            for (let pos=0; pos<file.size; pos+=intakeBlock) {
              blocks.push(await digest(await file.slice(pos,pos+intakeBlock).arrayBuffer()));
              if (stopped) return;
              progress("核对本地文件",Math.min(file.size,pos+intakeBlock),file.size);
            }
            signature = await digest(new TextEncoder().encode(blocks.join("")));
          }
          if (stopped) return;
          progress("确认续传位置",0,file.size);
          const session = await request("upload",{kind,name:file.name,size:file.size,signature});
          const id = intakeToken(session.upload), chunk = session.chunk;
          let pos = session.offset;
          if (chunk!==intakeBlock || !Number.isSafeInteger(pos) || pos<0 || pos>file.size ||
              (pos<file.size && pos%chunk!==0)) throw Error("续传位置异常，请刷新记录后重新选择原件。");
          progress("正在上传",pos,file.size);
          while (!stopped && pos < file.size) {
            const next = Math.min(file.size,pos+chunk);
            const receipt = await request("chunk/"+id+"/"+(pos/chunk),file.slice(pos,next));
            if (receipt.offset!==next) throw Error("分片进度未确认，请刷新核对后续传。");
            pos = next;
            progress("正在上传",pos,file.size);
          }
          if (stopped) return;
          pause.hidden = true;
          stage.textContent = "正在核对并保存原件…";
          const result = await request("finish/"+id,null);
          const savedId = intakeToken(result.id);
          clearFile();
          tell("feedback","已收到资料，正在检查格式和保护状态…");
          try {
            const report = await request("check/"+savedId,null);
            tell("feedback","已补交。"+resultText(report));
          } catch(e) {
            if (live()) tell("feedback","已收到资料，尚未确认检查结果。请刷新记录并重新检查。"+e.message,true);
          }
        } finally {
          if (file) {
            stage.textContent = stopped?"已暂停":"未确认完成，请核对记录";
            go.textContent = "继续上传";
          }
        }
      });
    };
    refresh();
  };
  load();
})();

