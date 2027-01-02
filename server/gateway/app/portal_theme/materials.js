(() => {
  "use strict";
  const $ = selector => document.querySelector(selector);
  const tabs = Array.from(document.querySelectorAll("#modules button"));
  const moduleTitle = key => tabs.find(b => b.dataset.module === key).querySelector("span").firstChild.textContent;
  const moduleKeys = tabs.map(b => b.dataset.module);
  const fileDialog = $("#file-dialog");
  const folderDialog = $("#folder-dialog");
  const pageSize = 60;
  const state = { module:"selection", folder:"", limit:pageSize };
  let catalog, directory, editFolder, editFile, busy = false, serial = 0, timer;

  function el(name, cls, text) {
    const node = document.createElement(name);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }
  function icon(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.classList.add("icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS(svg.namespaceURI, "use");
    use.setAttribute("href", "#" + name);
    svg.append(use);
    return svg;
  }
  function tool(title, action, glyph) {
    const node = el("button", "tool");
    node.type = "button";
    node.title = title;
    node.setAttribute("aria-label", title);
    if (glyph) node.append(icon(glyph));
    node.onclick = action;
    return node;
  }
  function size(bytes) {
    const units = ["B", "KiB", "MiB", "GiB"];
    let i = 0;
    while (bytes >= 1024 && i < 3) { bytes /= 1024; i++; }
    return Number(bytes.toFixed(1)) + " " + units[i];
  }
  const dateFormat = new Intl.DateTimeFormat("zh-CN", {
    year:"numeric", month:"2-digit", day:"2-digit", timeZone:"Asia/Shanghai"
  });
  function flash(msg) {
    clearTimeout(timer);
    $("#notice").textContent = msg;
    $("#notice").hidden = false;
    timer = setTimeout(() => { $("#notice").hidden = true; }, 3000);
  }

  // Never persist the catalog, grants or selected attachment in browser storage.
  function purge() {
    serial++;
    catalog = directory = editFile = editFolder = null;
    $("#library").hidden = $("#identity").hidden = $("#notice").hidden = true;
    for (const dialog of [fileDialog, folderDialog]) {
      dialog.close();
      dialog.querySelector("form").reset();
      dialog.querySelector(".error").textContent = "";
    }
    for (const id of ["identity","files","folders","active-name","file-count","mobile-folder","destination","current"]) {
      $("#" + id).replaceChildren();
    }
    resetFilters();
    state.folder = "";
  }
  function gate(status) {
    purge();
    const [title, text] = ({
      0:["正在核对部门权限", "仅限材料部品部成员访问。"],
      401:["请先登录公司账号", "登录后将核对您的材料部品部成员身份。"],
      403:["当前账号无访问权限", "仅限材料部品部成员访问。如部门信息有误，请联系部门负责人核对。"]
    })[status] || ["暂时无法打开数据库", "未能获取部门授权或资料，请稍后重试。"];
    $("#gate-title").textContent = title;
    $("#gate-body").textContent = text;
    $("#gate").hidden = false;
    $("#login").hidden = status !== 401;
    $("#retry").hidden = !status || status === 401;
  }

  async function api(path, body, signal) {
    const post = body !== undefined;
    const binary = body instanceof Blob;
    const timeout = AbortSignal.timeout(60000);
    const opts = { cache:"no-store", credentials:"same-origin", redirect:"error", signal: signal ? AbortSignal.any([signal, timeout]) : timeout };
    if (post) {
      opts.method = "POST";
      opts.headers = { "X-Maimi-Materials":"1" };
      if (body !== null) {
        opts.headers["Content-Type"] = binary ? "application/octet-stream" : "application/json";
        opts.body = binary ? body : JSON.stringify(body);
      }
    }
    let response;
    try { response = await fetch("./api/" + path, opts); }
    catch {
      if (signal?.aborted) throw new Error("已取消上传。");
      throw new Error("连接中断或超时。请刷新列表并核对结果后再试。");
    }
    const result = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = typeof result?.detail === "string" && /[\u4e00-\u9fff]/.test(result.detail) ? result.detail : "";
      const fallback = response.status === 409 ? "这条记录已更新。请刷新列表后再试。" : "无法完成操作，请稍后重试。";
      const denied = [401,403].includes(response.status) || result?.detail === "materials_access_unavailable";
      throw Object.assign(new Error(detail || fallback), {status:response.status, denied});
    }
    return result;
  }

  async function load(message) {
    const job = ++serial;
    $("#refresh-btn").disabled = true;
    $("#library").inert = true;
    try {
      const data = await api("catalog");
      if (job !== serial) return;
      if (!data?.me || !Array.isArray(data.folders) || !Array.isArray(data.files)) throw new Error();
      catalog = data;
      directory = new Map(data.folders.map(f => [f.id, f]));
      $("#identity").textContent = "当前工号 " + data.me;
      $("#identity").hidden = $("#library").hidden = false;
      $("#gate").hidden = true;
      render();
      if (message) flash(message);
    } catch (error) {
      if (job === serial) gate(error.status || 503);
    } finally {
      $("#refresh-btn").disabled = false;
      $("#library").inert = false;
    }
  }

  function resetFilters() {
    $("#query").value = "";
    $("#scope").value = "all";
    state.limit = pageSize;
  }
  function choose(folder) {
    state.folder = folder;
    resetFilters();
    render();
  }
  function render() {
    for (const tab of tabs) tab.setAttribute("aria-pressed", String(tab.dataset.module === state.module));
    const folders = catalog.folders.filter(f => f.module === state.module);
    const tally = new Map(folders.map(f => [f.id, 0]));
    let count = 0;
    for (const file of catalog.files) {
      if (!tally.has(file.folder)) continue;
      count++;
      tally.set(file.folder, tally.get(file.folder) + 1);
    }
    if (!tally.has(state.folder)) state.folder = "";
    const sidebar = $("#folders");
    const mobile = $("#mobile-folder");
    sidebar.replaceChildren();
    mobile.replaceChildren();
    function add(folder, n) {
      const row = el("div", "folder");
      const key = folder?.id ?? "";
      const name = folder?.name ?? "全部附件";
      const selected = key === state.folder;
      const pick = el("button", "choose");
      pick.title = name;
      pick.type = "button";
      pick.setAttribute("aria-pressed", String(selected));
      pick.append(icon(folder ? "folder-icon" : "layers"), el("span", null, name), el("small", null, n));
      pick.onclick = () => {
        const scroll = sidebar.scrollTop;
        choose(key);
        sidebar.scrollTop = scroll;
        sidebar.querySelector(".selected .choose").focus({preventScroll:true});
      };
      row.append(pick);
      if (folder) row.append(tool("重命名 " + name, () => showFolder(folder), "pencil"));
      row.classList.toggle("selected", selected);
      sidebar.append(row);
      mobile.add(new Option(name + " (" + n + ")", key, false, selected));
    }
    add(null, count);
    for (const folder of folders) add(folder, tally.get(folder.id));
    $("#rename").hidden = !state.folder;
    $("#new-file").disabled = !folders.length;
    $("#new-file").title = folders.length ? "上传附件" : "请先创建子模块";
    renderFiles();
  }

  function fileRow(file) {
    const row = el("li", "file-row");
    const ext = file.name.split(".").pop().toUpperCase();
    const kind = ({ ZIP:"archive", "7Z":"archive", PDF:"pdf", DOC:"doc", DOCX:"doc" })[ext] || "";
    const body = el("div", "file-body");
    const filename = el("a", "filename", file.name);
    const link = "./api/download/" + encodeURIComponent(file.id);
    filename.href = link;
    filename.download = file.name;
    filename.title = "下载 " + file.name;
    const meta = el("div", "meta");
    const folder = directory.get(file.folder).name;
    const path = el("span", "path", folder);
    path.title = folder;
    const visibility = el("span", file.private ? "secure" : "", file.private ? "保密" : "部门共享");
    if (file.private) visibility.prepend(icon("lock"));
    meta.append(visibility, el("span", null, "v" + file.revision), path);
    body.append(filename, meta);
    if (file.note) body.append(el("p", "remark", file.note));
    const info = el("div", "info");
    const date = new Date(file.updated);
    const stamp = el("time", null, Number.isNaN(date.valueOf()) ? "—" : dateFormat.format(date));
    stamp.title = file.updated;
    info.append(stamp, el("span", null, size(file.size)));
    const buttons = el("div", "file-buttons");
    if (file.manage) {
      const edit = tool("更新 " + file.name, () => showFile(file));
      edit.textContent = "更新";
      buttons.append(edit);
    }
    const download = el("a");
    download.href = link;
    download.download = file.name;
    download.title = "下载 " + file.name;
    download.setAttribute("aria-label", download.title);
    download.append(icon("download"));
    buttons.append(download);
    row.append(el("span", "format " + kind, ext.slice(0, 4)), body, info, buttons);
    return row;
  }

  function renderFiles() {
    const term = $("#query").value.trim().toLowerCase();
    const scope = $("#scope").value;
    const matches = catalog.files.filter(file => {
      const folder = directory.get(file.folder);
      if (folder?.module !== state.module || (state.folder && file.folder !== state.folder)) return false;
      if (scope === "private" && !file.private || scope === "public" && file.private || scope === "own" && !file.owner) return false;
      return !term || [folder.name,file.name,file.note].some(s => s?.toLowerCase().includes(term));
    });
    matches.sort(({
      recent:(a,b) => Date.parse(b.updated) - Date.parse(a.updated),
      name:(a,b) => a.name.localeCompare(b.name, "zh-CN", {numeric:true}),
      size:(a,b) => b.size - a.size
    })[$("#sort").value]);
    $("#active-name").textContent = directory.get(state.folder)?.name || "全部附件";
    $("#file-count").textContent = matches.length + " 份";
    $("#files").replaceChildren(...matches.slice(0, state.limit).map(fileRow));
    $("#more").hidden = matches.length <= state.limit;
    $("#empty").hidden = matches.length > 0;
    if (matches.length) return;
    const filtered = term || scope !== "all";
    const start = $("#new-file").disabled;
    $("#empty-title").textContent = filtered ? "未找到匹配文件" : start ? "还没有子模块" : "暂无可见附件";
    $("#empty-help").textContent = filtered ? "试试其他关键词或筛选条件。" :
      start ? "按产品类别或项目新建子模块，再上传附件。" : "选择所属子模块后即可添加资料。";
    $("#empty-action").textContent = filtered ? "清除筛选" : start ? "新建子模块" : "上传附件";
    $("#empty-action").onclick = () => filtered ? choose(state.folder) : start ? showFolder() : showFile();
  }

  function showFolder(folder) {
    editFolder = folder;
    $("#folder-form .error").hidden = true;
    $("#folder-heading").textContent = folder ? "重命名子模块" : "新建子模块";
    $("#folder-module").textContent = moduleTitle(state.module) + " · 子模块名称对全体部门成员可见";
    $("#folder-name").value = folder?.name || "";
    folderDialog.showModal();
    $("#folder-name").select();
  }
  function privacy() {
    const restricted = $("#privacy").value === "private";
    $("#grants").hidden = !restricted;
    $("#shared-help").hidden = restricted;
    $("#confirm-wrap").hidden = restricted || !editFile?.private;
    $("#confirm").checked = false;
    $("#confirm").required = !$("#confirm-wrap").hidden;
  }
  function showFile(file) {
    editFile = file;
    $("#file-form").reset();
    $("#file-form .error").hidden = $("#progress").hidden = true;
    $("#file-heading").textContent = file ? "更新附件" : "上传附件";
    $("#file-label").textContent = file ? "替换附件（可选，文件名随之更新）" : "选择附件";
    $("#file").required = !file;
    $("#current").hidden = !file;
    $("#current").textContent = file ? file.name + " · v" + file.revision : "";
    $("#save-file").textContent = file ? "保存更改" : "上传";
    const locations = $("#destination");
    locations.replaceChildren(new Option("请选择子模块", ""));
    for (const key of moduleKeys) {
      const group = el("optgroup");
      group.label = moduleTitle(key);
      for (const f of catalog.folders) {
        if (f.module === key) group.append(new Option(f.name, f.id));
      }
      if (group.childElementCount) locations.append(group);
    }
    locations.value = file?.folder || state.folder;
    $("#note").value = file?.note || "";
    $("#privacy").value = !file || file.private ? "private" : "public";
    $("#privacy").disabled = !!file && !file.owner;
    $("#readers").value = (file?.readers || []).join(", ");
    privacy();
    fileDialog.showModal();
    fileDialog.scrollTop = 0;
  }

  async function saveFolder() {
    const name = $("#folder-name").value.trim();
    if (!name) throw new Error("请输入子模块名称。");
    const payload = {module:state.module, name};
    if (editFolder) Object.assign(payload, {id:editFolder.id, revision:editFolder.revision});
    const saved = await api("folder", payload);
    if (!saved?.id || typeof saved.id !== "string" || (editFolder && saved.id !== editFolder.id)) {
      throw new Error("未能确认子模块已保存。请关闭窗口并刷新列表核对，避免重复提交。");
    }
    state.folder = saved.id;
    resetFilters();
    return editFolder ? "子模块已重命名" : "已创建子模块";
  }

  function confirmFile(saved, payload) {
    const revision = payload.id ? payload.revision + 1 : 1;
    if (typeof saved?.id !== "string" || !saved.id || (payload.id && saved.id !== payload.id) ||
        saved.revision !== revision) {
      throw new Error("未能确认附件已保存。请关闭窗口并刷新列表核对，避免重复提交。");
    }
  }

  async function upload(payload, file, signal) {
    if (!file.size || file.size > 512 * 1024 * 1024) throw new Error("请选择非空文件，最大 512 MiB。");
    if (!$("#file").accept.split(",").includes("." + file.name.split(".").pop().toLowerCase())) {
      throw new Error("不支持此文件类型，请查看格式说明。");
    }
    const meter = $("#meter");
    $("#progress").hidden = false;
    meter.value = 0;
    $("#percent").textContent = "准备上传";
    const ticket = await api("upload", {...payload, name:file.name, size:file.size}, signal);
    if (typeof ticket?.upload !== "string" || !ticket.upload) throw new Error("未能开始上传，请稍后重试。");
    const id = encodeURIComponent(ticket.upload);
    try {
      const step = ticket.chunk;
      if (!Number.isSafeInteger(step) || step < 1 || ticket.size !== file.size || ticket.offset !== 0) {
        throw new Error("未能确认上传起点，请稍后重试。");
      }
      for (let from = 0, i = 0; from < file.size; from += step, i++) {
        if (signal?.aborted) throw new Error("已取消上传。");
        const end = Math.min(from + step, file.size);
        const receipt = await api("chunk/" + id + "/" + i, file.slice(from, end), signal);
        if (receipt?.offset !== end) throw new Error("未能确认分片进度，请重新上传。");
        meter.value = Math.floor(end / file.size * 100);
        $("#percent").textContent = meter.value + "%";
      }
      $("#percent").textContent = "正在保存";
      confirmFile(await api("finish/" + id, null, signal), payload);
    } catch (error) {
      // Unlike CE, the library always starts a fresh upload on retry. Release
      // the unfinished transfer only. A committed file has no pending ticket.
      const cancel = new AbortController();
      const deadline = setTimeout(() => cancel.abort(), 5000);
      try { await api("cancel/" + id, null, cancel.signal); }
      catch { /* No pending ticket, or cleanup deferred to server expiry. */ }
      finally { clearTimeout(deadline); }
      throw error;
    }
  }

  async function saveFile(signal) {
    const restricted = $("#privacy").value === "private";
    const readers = restricted ? [...new Set($("#readers").value.toUpperCase().split(/[\s,，;；、]+/).filter(id => id && id !== catalog.me))] : [];
    if (readers.length > 50) throw new Error("最多指定 50 位成员。");
    const payload = {folder:$("#destination").value, note:$("#note").value.trim(), private:restricted, readers};
    if (editFile) Object.assign(payload, {id:editFile.id, revision:editFile.revision});
    const file = $("#file").files[0];
    if (file) await upload(payload, file, signal);
    else if (editFile) confirmFile(await api("file", payload, signal), payload);
    else throw new Error("请选择要上传的附件。");
    state.module = directory.get(payload.folder).module;
    state.folder = payload.folder;
    resetFilters();
    $("#sort").value = "recent";
    return editFile ? "附件已更新" : "附件已上传";
  }

  function connectForm(dialog, save) {
    const form = dialog.querySelector("form");
    const err = dialog.querySelector(".error");
    const cancelBtn = dialog.querySelector(".cancel");
    let abortCtrl = null;
    dialog.oncancel = event => { if (busy) event.preventDefault(); };
    cancelBtn.onclick = () => {
      if (busy && abortCtrl) abortCtrl.abort();
      else dialog.close();
    };
    dialog.onclose = () => {
      form.reset();
      if (dialog === fileDialog) {
        $("#current").textContent = "";
        $("#destination").replaceChildren();
        editFile = null;
      } else editFolder = null;
    };
    form.onsubmit = async event => {
      event.preventDefault();
      if (busy) return;
      busy = true;
      abortCtrl = new AbortController();
      err.hidden = true;
      const controls = Array.from(form.elements).filter(item => !item.disabled && item !== cancelBtn);
      controls.forEach(item => { item.disabled = true; });
      try {
        const message = await save(abortCtrl.signal);
        dialog.close();
        await load(message);
      } catch (error) {
        $("#progress").hidden = true;
        if (error.denied) { gate(error.status); return; }
        err.textContent = error.message;
        err.hidden = false;
        err.scrollIntoView({block:"center"});
      } finally {
        controls.forEach(item => { item.disabled = false; });
        abortCtrl = null;
        busy = false;
      }
    };
  }

  connectForm(folderDialog, saveFolder);
  connectForm(fileDialog, saveFile);
  for (const button of tabs) {
    button.onclick = () => { state.module = button.dataset.module; choose(""); };
  }
  $("#mobile-folder").onchange = event => choose(event.target.value);
  $("#new-folder").onclick = () => showFolder();
  $("#rename").onclick = () => showFolder(directory.get(state.folder));
  $("#new-file").onclick = () => showFile();
  $("#privacy").onchange = privacy;
  $("#query").oninput = $("#scope").onchange = $("#sort").onchange = () => { state.limit = pageSize; renderFiles(); };
  $("#more").onclick = () => { state.limit += pageSize; renderFiles(); };
  $("#refresh-btn").onclick = $("#retry").onclick = () => load();
  window.addEventListener("beforeunload", event => {
    if (busy) { event.preventDefault(); event.returnValue = true; }
  });
  window.addEventListener("pagehide", () => gate(0));
  window.addEventListener("pageshow", event => { if (event.persisted) load(); });
  load();
})();
