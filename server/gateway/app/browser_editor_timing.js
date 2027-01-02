/* No request of its own. A single duration can ride on the next normal foreground presence. */
(function installEditorTiming() {
  if (location.pathname !== '/maimi/web/chat') return;
  const nav = performance.getEntriesByType('navigation')[0];
  if (!nav || !['navigate', 'reload', 'back_forward'].includes(nav.type)) return;
  const clock = () => performance.timeOrigin + performance.now();
  const cap = 600000;
  const age = () => clock() - start;
  let source = nav.type === 'reload' ? 'reload' : 'chat';
  let start = nav.responseStart > 0 ? performance.timeOrigin + nav.responseStart : null;
  const iam = location.hash === '#maimi-editor-sample';
  if (iam || location.hash === '#maimi-workspace-sample') {
    try {
      const key = 'maimi.iam.editor.start.v1';
      const saved = Number(sessionStorage.getItem(key));
      sessionStorage.removeItem(key);
      if (nav.type === 'navigate' && saved > 0 && saved <= performance.timeOrigin && clock() - saved < cap) {
        source = iam ? 'iam' : 'workspace';
        window.maimiEntryPhase?.('arrive', iam);
        start = saved;
      }
    } catch { /* The chat document can still be measured without storage. */ }
    try { history.replaceState(history.state, '', location.pathname + location.search); } catch {}
  }
  const selector = '[data-composer-seat] [data-composer-input][role="textbox"][contenteditable="true"]';
  let elapsed, pendingTimer, frame, stopped = false;
  function cancel() { clearTimeout(pendingTimer); cancelAnimationFrame(frame); }
  function stop() {
    stopped = true;
    cancel();
    document.removeEventListener('visibilitychange', visibility);
  }
  function visibility() {
    if (stopped) return;
    cancel();
    // Never charge background time to a login, workspace entry or reload.
    source = 'resume';
    if (!document.hidden) { start = clock(); measure(); }
  }
  window.addEventListener('pagehide', () => { elapsed = undefined; stop(); }, {once:true});
  document.addEventListener('visibilitychange', visibility);
  function take() {
    const value = elapsed;
    elapsed = undefined;
    return value;
  }
  if (source === 'iam') window.__MAIMI_TAKE_EDITOR_MS__ = () => source === 'iam' ? take() : undefined;
  if (source === 'workspace') window.__MAIMI_TAKE_WORKSPACE_EDITOR_MS__ = () => source === 'workspace' ? take() : undefined;
  window.__MAIMI_TAKE_PAGE_EDITOR_MS__ = () => {
    if (elapsed !== undefined && source !== 'iam' && source !== 'workspace') return {source, ms:take()};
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
    if (stopped || document.hidden) return;
    if (start === null || age() < 0 || age() > cap) { stop(); return; }
    const editor = editable();
    if (!editor) { pendingTimer = setTimeout(measure, 100); return; }
    frame = requestAnimationFrame(() => { frame = requestAnimationFrame(() => {
      if (stopped || document.hidden) return;
      if (age() > cap) { stop(); return; }
      if (editable() !== editor) { pendingTimer = setTimeout(measure, 100); return; }
      elapsed = Math.round(age());
      if (window.__MEGMEET_CLOUD_RECOVERY__?.readyForSend?.()) window.maimiEntryPhase?.('ready');
      stop();
      window.dispatchEvent(new Event('maimi:editor-sample-ready'));
    }); });
  }
  measure();
})();

// Measure the first visible answer in this document, including the send check.
// No message text, request body or session identifier is read or reported.
(function installReplyTiming() {
  if (location.pathname !== '/maimi/web/chat') return;
  const user = '[data-chat-flow-kind="user"][data-chat-turn]';
  const assistant = '[data-chat-flow-kind="assistant-step"][data-chat-group-part="response"]';
  function last(root, selector) {
    const nodes = root?.querySelectorAll(selector);
    return nodes?.[nodes.length - 1];
  }
  function visibleText(body) {
    if (!body || (body.checkVisibility && !body.checkVisibility({opacityProperty:true,visibilityProperty:true}))) return false;
    // Inspect only the geometry of the first laid-out character. A response
    // container can already be visible while its text is clipped or covered.
    const nodes = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    for (let n = 0; n < 16; n++) {
      const text = nodes.nextNode();
      if (!text) break;
      if (!text.length) continue;
      range.setStart(text,0);
      range.setEnd(text,1);
      const box = range.getBoundingClientRect();
      if (!box.height || !box.width) continue;
      const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
      return !!hit && body.contains(hit);
    }
    return false;
  }
  let pending, sample;
  function stop() {
    if (!pending) return;
    clearTimeout(pending.timer);
    cancelAnimationFrame(pending.frame);
    pending = undefined;
  }
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });
  window.addEventListener('pagehide', () => { stop(); sample = undefined; });
  window.__MAIMI_TAKE_VISIBLE_REPLY_MS__ = () => {
    const result = sample;
    sample = undefined;
    return result;
  };
  window.__MAIMI_BEGIN_VISIBLE_REPLY__ = () => {
    // Overlapping submissions cannot be reliably attributed from the rendered page.
    if (pending) { stop(); return; }
    if (document.hidden || sample !== undefined) return;
    const composer = document.querySelector('[data-composer-seat]');
    const initial = document.querySelector('[data-chat-flow]');
    if (!composer) return;
    const previous = last(initial, user);
    const started = performance.now();
    const item = pending = {};
    const elapsed = () => performance.now() - started;
    function check() {
      if (pending !== item) return;
      if (!composer.isConnected || document.hidden || elapsed() > 120000) return stop();
      const flow = document.querySelector('[data-chat-flow]');
      if (initial && initial !== flow) return stop();
      const prompt = last(flow, user);
      if (prompt && prompt !== previous && (!previous || previous.dataset.chatTurn !== prompt.dataset.chatTurn)) {
        const answer = last(flow, assistant);
        if (answer && answer.dataset.chatTurn === prompt.dataset.chatTurn) {
          const body = answer.querySelector('[data-text-interaction-source]');
          if (visibleText(body)) {
            if (item.visible === body) { sample = Math.round(elapsed()); return stop(); }
            item.visible = body;
            item.frame = requestAnimationFrame(check);
            return;
          }
        }
      }
      item.visible = null;
      item.timer = setTimeout(check, elapsed() < 5000 ? 100 : 500);
    }
    return ok => {
      if (pending !== item) return;
      if (!ok) return stop();
      item.frame = requestAnimationFrame(check);
    };
  };
})();
