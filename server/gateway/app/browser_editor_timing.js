/* No request of its own. A single duration can ride on the next normal foreground presence. */
(function installEditorTiming() {
  const iam = location.hash === '#maimi-editor-sample';
  if (!iam && location.hash !== '#maimi-workspace-sample') return;
  let start;
  try {
    const key = 'maimi.iam.editor.start.v1';
    start = Number(sessionStorage.getItem(key));
    sessionStorage.removeItem(key);
    history.replaceState(history.state, '', location.pathname + location.search);
  } catch { return; }
  const clock = () => performance.timeOrigin + performance.now();
  const cap = 600000;
  const age = () => clock() - start;
  if (!(start > 0 && age() >= 0 && age() < cap) || document.hidden ||
      performance.getEntriesByType('navigation')[0]?.type !== 'navigate') return;
  const selector = '[data-composer-seat] [data-composer-input][role="textbox"][contenteditable="true"]';
  let elapsed, pendingTimer, stopped = false;
  const stop = () => { stopped = true; clearTimeout(pendingTimer); };
  const abandon = () => { elapsed = undefined; stop(); };
  document.addEventListener('visibilitychange', () => { if (document.hidden && !stopped) abandon(); });
  window.addEventListener('pagehide', abandon, {once:true});
  window[iam ? '__MAIMI_TAKE_EDITOR_MS__' : '__MAIMI_TAKE_WORKSPACE_EDITOR_MS__'] = () => {
    const value = elapsed;
    elapsed = undefined;
    return value;
  };
  function editable() {
    if (document.hidden || !window.__MEGMEET_CLOUD_RECOVERY__?.readyForTyping?.()) return null;
    const editors = document.querySelectorAll(selector);
    for (const editor of editors) {
      if (!editor.isContentEditable || editor.closest('[inert],[aria-disabled="true"],[hidden],[aria-hidden="true"]')) continue;
      const rect = editor.getBoundingClientRect();
      if (!rect.width || !rect.height) continue;
      if (typeof editor.checkVisibility === 'function') {
        if (!editor.checkVisibility({opacityProperty:true, visibilityProperty:true})) continue;
      } else {
        if (getComputedStyle(editor).visibility !== 'visible') continue;
        let visible = true;
        for (let node = editor; node; node = node.parentElement) {
          const style = getComputedStyle(node);
          if (style.opacity === '0' || style.contentVisibility === 'hidden') { visible = false; break; }
        }
        if (!visible) continue;
      }
      const x = (Math.max(rect.left, 0) + Math.min(rect.right, innerWidth)) / 2;
      const y = (Math.max(rect.top, 0) + Math.min(rect.bottom, innerHeight)) / 2;
      const hit = document.elementFromPoint(x, y);
      if (hit && editor.contains(hit)) return editor;
    }
    return null;
  }
  function measure() {
    if (stopped || age() > cap || document.hidden) { stop(); return; }
    const editor = editable();
    if (!editor) { pendingTimer = setTimeout(measure, 100); return; }
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (stopped || age() > cap || document.hidden) { stop(); return; }
      if (editable() !== editor) { pendingTimer = setTimeout(measure, 100); return; }
      elapsed = Math.round(age());
      stop();
      window.dispatchEvent(new Event('maimi:editor-sample-ready'));
    }));
  }
  measure();
})();
