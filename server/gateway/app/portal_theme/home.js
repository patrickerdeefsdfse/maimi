(() => {
  "use strict";
  const $ = s => document.querySelector(s);
  const mast = $(".mast");
  const menu = $("#menu");
  const nav = Array.from(document.querySelectorAll("#navigation a[href^='#']"));
  const panels = nav.map(a => $(a.hash));
  const start = $("#start");
  // Write only the click time, never a URL, account, model selection or prompt.
  document.addEventListener("click", event => {
    if (event.defaultPrevented || document.hidden || event.button !== 0 ||
        event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest?.('a[href="/maimi/web/"]');
    if (!link || link.target || link.hasAttribute("download")) return;
    try {
      sessionStorage.setItem("maimi.portal.click.v1", String(Math.round(performance.timeOrigin + performance.now())));
    } catch { /* Navigation still works with storage blocked. */ }
  });
  const theme = $("#theme");
  // The public home has its own opt-in preference. Never read workspace settings.
  const themeKey = "maimi.portal.background.v1";
  function applyTheme(light) {
    const mode = light ? "light" : "dark";
    document.documentElement.dataset.theme = mode;
    theme.title = light ? "切换至黑绿背景" : "切换至白色背景";
    theme.setAttribute("aria-label", theme.title);
    $('meta[name="color-scheme"]').content = mode;
    $('meta[name="theme-color"]').content = light ? "#ffffff" : "#07110e";
  }
  let saved = null;
  try { saved = localStorage.getItem(themeKey); } catch { /* Storage may be disabled. */ }
  applyTheme(saved === "light");
  theme.addEventListener("click", () => {
    applyTheme(document.documentElement.dataset.theme !== "light");
    try { localStorage.setItem(themeKey, document.documentElement.dataset.theme); }
    catch { /* The current page still switches immediately. */ }
  });
  theme.hidden = menu.hidden = false;

  function toggleMenu(open) {
    menu.setAttribute("aria-expanded", String(open));
    mast.classList.toggle("open", open);
  }
  menu.addEventListener("click", event => {
    const open = !mast.classList.contains("open");
    toggleMenu(open);
    if (open && event.detail === 0) nav[0].focus();
  });
  document.addEventListener("click", e => {
    if (!menu.contains(e.target)) {
      toggleMenu(false);
      const anchor = e.target.closest("#navigation a[href^='#']");
      if (anchor) $(anchor.hash).focus({preventScroll:true});
    }
  });
  document.addEventListener("keydown", e => {
    if (e.key === "Escape" && mast.classList.contains("open")) {
      toggleMenu(false);
      menu.focus();
    }
  });
  mast.addEventListener("focusout", e => {
    if (e.relatedTarget && !mast.contains(e.relatedTarget)) toggleMenu(false);
  });
  // Only copy the public installation page, without the current query or hash.
  const copyInstall = $("#copy-install");
  const manual = $("#install-url");
  const copyStatus = $("#copy-status");
  if (location.protocol === "https:" || location.protocol === "http:") {
    const installUrl = new URL("/maimi/download", location.origin).href;
    copyInstall.hidden = false;
    copyInstall.addEventListener("click", async () => {
      manual.hidden = true;
      copyStatus.textContent = "";
      try {
        await navigator.clipboard.writeText(installUrl);
        copyStatus.textContent = "链接已复制，请在公司电脑上打开。";
      } catch {
        copyStatus.textContent = "请长按下方链接复制，在公司电脑上打开。";
        manual.value = installUrl;
        manual.hidden = false;
        manual.focus();
        manual.select();
      }
    });
  }
  // Search only the public destinations above. No employee data or requests.
  const finder = $("#finder");
  const jump = $("#jump");
  if (typeof finder.showModal === "function") {
    const query = $("#query");
    const targets = Array.from(finder.querySelectorAll("a"));
    const normalize = text => text.normalize("NFKC").toLowerCase().replace(/\s+/g, "");
    const index = targets.map((a, i) => {
      a.id = "destination-" + i;
      return [a.textContent, ...a.dataset.keywords.split(" ")].map(normalize);
    });
    let current;
    function highlight(next) {
      current?.removeAttribute("aria-current");
      current = next;
      if (!next) {
        query.removeAttribute("aria-describedby");
        return;
      }
      next.setAttribute("aria-current", "true");
      query.setAttribute("aria-describedby", next.id);
      if (finder.open) next.scrollIntoView({block:"nearest"});
    }
    const enabled = a => !a.hidden && a.hasAttribute("href") && !a.hasAttribute("aria-disabled");
    function filterTargets() {
      const term = normalize(query.value);
      targets.forEach((a, i) => { a.hidden = !index[i].some(token => token.includes(term)); });
      $("#no-match").hidden = targets.some(a => !a.hidden);
      highlight(targets.find(enabled));
    }
    function showFinder() {
      if (finder.open) return;
      toggleMenu(false);
      query.value = "";
      filterTargets();
      finder.showModal();
      query.focus();
      $("#destinations").scrollTop = 0;
    }
    if (/Mac|iPhone|iPad/.test(navigator.platform)) {
      jump.querySelector("kbd").textContent = "⌘ K";
      jump.title = "查找入口 (⌘ K)";
    }
    jump.hidden = false;
    jump.addEventListener("click", showFinder);
    query.addEventListener("input", filterTargets);
    finder.addEventListener("focusin", e => {
      if (targets.includes(e.target) && enabled(e.target)) highlight(e.target);
    });
    document.addEventListener("keydown", e => {
      if (e.isComposing || e.keyCode === 229 || e.defaultPrevented || e.altKey || e.shiftKey) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        showFinder();
      }
    });
    finder.addEventListener("keydown", e => {
      if (e.isComposing || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      if (e.keyCode === 229) return;
      if (e.key === "Escape") {
        e.preventDefault();
        finder.close();
      } else if (e.key === "Enter" && e.target === query) {
        e.preventDefault();
        if (current && enabled(current)) current.click();
      } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        const matches = targets.filter(enabled);
        if (!matches.length) return;
        e.preventDefault();
        const i = matches.indexOf(current);
        const next = matches[(i + (e.key === "ArrowDown" ? 1 : -1) + matches.length) % matches.length];
        if (e.target === query) highlight(next);
        else next.focus();
      }
    });
    finder.addEventListener("click", e => {
      const anchor = e.target.closest("a");
      if (anchor && !enabled(anchor)) {
        e.preventDefault();
        return;
      }
      if (anchor || e.target.closest("button") || e.target === finder) {
        finder.close();
        if (anchor?.hash) $(anchor.hash).focus({preventScroll:true});
      }
    });
    finder.addEventListener("close", () => {
      if (!finder.open) {
        query.value = "";
        if (document.activeElement === document.body) jump.focus({preventScroll:true});
      }
    });
    addEventListener("pagehide", () => { if (finder.open) finder.close(); });
  }
  function syncNavigation() {
    const top = mast.offsetHeight + 60;
    const rects = panels.map(el => el.getBoundingClientRect());
    let current = 0;
    const end = scrollY > 0 && Math.ceil(scrollY + innerHeight) >= document.documentElement.scrollHeight - 2;
    rects.forEach((r, i) => {
      if (r.top <= top || (end && r.top < innerHeight)) current = i;
    });
    // On wide screens the news and models sections start at the same height.
    if ((current === 3 && Math.abs(rects[3].top - rects[2].top) < 3) || end) {
      const selected = nav.findIndex(a => a.hash === location.hash);
      if (selected > 0 && rects[selected].top < innerHeight && rects[selected].bottom > top) {
        current = selected;
      } else if (current === 3 && Math.abs(rects[3].top - rects[2].top) < 3) current = 2;
    }
    const condensed = start.getBoundingClientRect().bottom < top - 60;
    mast.classList.toggle("solid", scrollY > 30);
    mast.classList.toggle("condensed", condensed);
    nav.forEach((a, i) => {
      if (i === current && !a.hasAttribute("aria-current")) a.setAttribute("aria-current","location");
      if (i !== current && a.hasAttribute("aria-current")) a.removeAttribute("aria-current");
    });
  }
  let pending = false;
  function updateNav() {
    if (pending) return;
    pending = true;
    requestAnimationFrame(() => { pending = false; syncNavigation(); });
  }
  ["scroll","resize","hashchange","pageshow"].forEach(name => addEventListener(name,updateNav,{passive:true}));
  syncNavigation();
  document.addEventListener("toggle",updateNav,true);

  const privacy = $("#privacy");
  function openPrivacy() {
    if (location.hash === "#privacy") privacy.open = true;
  }
  $('a[href="#privacy"]').addEventListener("click", () => { privacy.open = true; });
  addEventListener("hashchange", openPrivacy);
  openPrivacy();

  // Read grants only on demand. Never persist the employee's list.
  const mine = $("#mine"), button = $("#mine-tab"), note = $("#model-note");
  let controller;
  function item(tag, value, kind) {
    const el = document.createElement(tag);
    if (kind) el.className = kind;
    el.textContent = value;
    return el;
  }
  function closeModels() {
    controller?.abort();
    controller = null;
    mine.replaceChildren();
    mine.hidden = true;
    note.hidden = false;
    button.setAttribute("aria-expanded","false");
    button.textContent = "查看可用模型";
    updateNav();
  }
  function showLogin() {
    const link = item("a","进入网页版登录 ↗");
    link.href = "/maimi/web/";
    mine.replaceChildren(item("p","请先用公司账号登录。","hint"),link);
  }
  async function loadModels() {
    controller?.abort();
    button.setAttribute("aria-expanded","true");
    button.textContent = "收起列表";
    note.hidden = true;
    mine.hidden = false;
    if (location.protocol === "file:") return showLogin();
    const req = controller = new AbortController();
    const timeout = setTimeout(() => req.abort(), 10000);
    mine.replaceChildren(item("p","正在读取你的模型列表…","hint"));
    try {
      const res = await fetch("/v1/personal-model/models", {
        credentials:"same-origin", cache:"no-store", redirect:"error",
        headers:{Accept:"application/json"}, signal:req.signal
      });
      if (controller !== req) return;
      if (res.status === 401) return showLogin();
      if (res.status === 403) {
        mine.replaceChildren(item("p","当前账号暂无模型访问权限，请联系管理员。","hint"));
        return;
      }
      if (!res.ok) throw new Error();
      const {data,default_model} = await res.json();
      if (controller !== req) return;
      if (!Array.isArray(data)) throw new Error();
      const rows = document.createDocumentFragment();
      for (const model of data) {
        if (typeof model?.id !== "string" || !model.id.trim()) continue;
        const row = item("div","","model");
        const name = typeof model.name === "string" ? model.name.trim() : "";
        row.append(item("h3", name || model.id));
        if (default_model === model.id) row.append(item("span","默认","default"));
        rows.append(row);
      }
      mine.replaceChildren(rows.childNodes.length ? rows : item("p","当前账号还没有分配模型。","hint"));
    } catch {
      if (controller !== req) return;
      const retry = item("button","重新获取");
      retry.type = "button";
      retry.addEventListener("click", () => { button.focus({preventScroll:true}); loadModels(); });
      mine.replaceChildren(item("p","暂时无法读取模型列表。","hint"), retry);
    } finally {
      clearTimeout(timeout);
      if (controller === req) controller = null;
      updateNav();
    }
  }
  button.hidden = false;
  button.addEventListener("click", () => mine.hidden ? loadModels() : closeModels());
  addEventListener("pagehide", closeModels);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) closeModels();
  });
})();
