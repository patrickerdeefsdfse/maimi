/* Cosmetic only. The admission program owns all login, queue and recovery actions. */
(() => {
  "use strict";
  const key = "maimi.portal.background.v1";
  const root = document.documentElement;
  const theme = document.getElementById("theme");

  function apply(light) {
    root.dataset.theme = light ? "light" : "dark";
    theme.title = light ? "切换至黑绿背景" : "切换至白色背景";
    theme.setAttribute("aria-label", theme.title);
    document.querySelector('meta[name="color-scheme"]').content = root.dataset.theme;
    document.querySelector('meta[name="theme-color"]').content = light ? "#ffffff" : "#191d20";
  }
  function restore() {
    try { apply(localStorage.getItem(key) === "light"); }
    catch { apply(root.dataset.theme === "light"); }
  }
  restore();
  theme.hidden = false;
  theme.addEventListener("click", () => {
    apply(root.dataset.theme !== "light");
    try { localStorage.setItem(key, root.dataset.theme); }
    catch { /* This page remains usable if storage is disabled. */ }
  });
  window.addEventListener("pageshow", event => { if (event.persisted) restore(); });
  window.addEventListener("storage", event => { if (event.key === key || event.key === null) restore(); });
})();
