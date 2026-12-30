(() => {
  "use strict";
  const themeKey = "maimi.portal.background.v1";
  const root = document.documentElement;
  const theme = document.getElementById("theme");
  function apply(light) {
    root.dataset.theme = light ? "light" : "dark";
    theme.title = light ? "切换至黑绿背景" : "切换至白色背景";
    theme.setAttribute("aria-label", theme.title);
    document.querySelector('meta[name="color-scheme"]').content = root.dataset.theme;
    document.querySelector('meta[name="theme-color"]').content = light ? "#ffffff" : "#07110e";
  }
  function restore() {
    try { apply(localStorage.getItem(themeKey) === "light"); }
    catch { apply(root.dataset.theme === "light"); }
  }
  restore();
  theme.hidden = false;
  theme.addEventListener("click", () => {
    apply(root.dataset.theme !== "light");
    try { localStorage.setItem(themeKey, root.dataset.theme); }
    catch { /* Current page remains usable with storage blocked. */ }
  });
  window.addEventListener("pageshow", event => { if (event.persisted) restore(); });
  window.addEventListener("storage", event => { if (event.key === themeKey) restore(); });

  const status = document.querySelector(".live");
  for (const article of document.querySelectorAll("article")) {
    const button = document.createElement("button");
    const title = article.querySelector("h3").textContent;
    const text = article.querySelector("p");
    const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    const ref = document.createElementNS(icon.namespaceURI, "use");
    ref.setAttribute("href", "#copy");
    icon.setAttribute("aria-hidden", "true");
    icon.classList.add("icon");
    icon.append(ref);
    const label = document.createElement("span");
    label.textContent = "复制";
    button.type = "button";
    button.setAttribute("aria-label", "复制" + title + "模板");
    button.append(icon,label);
    article.append(button);
    let reset;
    button.addEventListener("click", async () => {
      status.textContent = "";
      clearTimeout(reset);
      try {
        await navigator.clipboard.writeText(text.textContent);
        label.textContent = "已复制";
        status.textContent = title + "模板已复制，可粘贴到麦米网页版。";
      } catch {
        const range = document.createRange();
        range.selectNodeContents(text);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        label.textContent = "请手动复制";
        status.textContent = "未能自动复制。已选中" + title + "模板，请手动复制。";
      }
      reset = setTimeout(() => { label.textContent = "复制"; }, 4000);
    });
  }

  const groups = Array.from(document.querySelectorAll("details"));
  function reveal() {
    const panel = groups.find(el => "#" + el.id === location.hash);
    if (panel) panel.open = true;
  }
  for (const panel of groups) {
    panel.addEventListener("toggle", () => {
      if (!panel.open) return;
      for (const other of groups) {
        if (other !== panel) other.open = false;
      }
      if (panel.getBoundingClientRect().bottom > window.innerHeight) {
        panel.scrollIntoView({block:"start"});
      }
    });
  }
  reveal();
  window.addEventListener("hashchange", reveal);
})();
