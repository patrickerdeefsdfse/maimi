/* A waiting message is never a prompt. Hand it to one verified composer
 * through a short-lived, encrypted same-tab record, only on explicit request. */
(() => {
  'use strict';
  const tag = document.documentElement?.dataset?.maimiDraft;
  const storage = 'maimi.waiting-draft.v1';
  const ttl = 300000;
  const bytes = value => new TextEncoder().encode(value);
  const decode = value => Uint8Array.from(atob(value), c => c.charCodeAt(0));
  const encode = value => {
    let out = '';
    for (let i = 0; i < value.length; i += 8192)
      out += String.fromCharCode(...value.subarray(i, i + 8192));
    return btoa(out);
  };
  async function keyFor(action) {
    const reply = await fetch('/v1/personal-cloud/web/session', {
      headers: {'X-Maimi-Draft': tag}, credentials: 'same-origin', cache: 'no-store',
      mode: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(10000)
    });
    if (!reply.ok) throw Error('draft unavailable');
    const {key} = await reply.json();
    return crypto.subtle.importKey('raw', decode(key), 'AES-GCM', false, [action]);
  }
  const params = ({id, until}) => ({
    name: 'AES-GCM', iv: Uint8Array.from(id.match(/../g), pair => parseInt(pair, 16)),
    additionalData: bytes(id + '/' + until)
  });

  const receipt = /[#&]maimi-draft=([0-9a-f]{32})$/.exec(location.hash);
  if (receipt) {
    // Remove only the random, non-secret locator. Preserve the timing fragment.
    try { history.replaceState(history.state, '', location.pathname + location.search + location.hash.slice(0, receipt.index)); }
    catch { return; }
  }
  // --- admission only ---
  // A receive-only replica may handle an existing handoff after host
  // recovery. Forward its locator without offering a new editor.
  if (location.pathname === '/maimi/web/' && (tag || receipt)) waiting();

  function waiting() {
    const panel = document.querySelector('.opening .panel');
    if (!panel) return;
    const form = document.createElement('section');
    form.className = 'waiting-draft';
    form.hidden = true;
    form.innerHTML = '<label for="draft-message">先写下你的问题</label>' +
      '<textarea id="draft-message" rows="3" autocomplete="off" spellcheck="false" placeholder="例如，帮我整理一份会议纪要"></textarea>' +
      '<p role="status">只在本页暂存。带入后可继续修改，不会自动发送。</p>' +
      '<div><button class="download" type="button" hidden>清空草稿</button>' +
      '<button class="primary" type="button" hidden>带草稿进入</button></div>';
    panel.append(form);
    const editor = form.querySelector('textarea'), hint = form.querySelector('p');
    const [clear, next] = form.querySelectorAll('button');
    let composing = false, moving = false, leaving = false, go;
    if (receipt) {
      // A host recovery redirected a handoff back through the admission page.
      editor.hidden = form.querySelector('label').hidden = true;
      hint.textContent = '正在恢复本次带入的草稿，请勿关闭页面。';
    }
    function update() {
      clear.hidden = !editor.value;
      next.hidden = !go;
      next.textContent = editor.value ? '带草稿进入' : '进入聊天';
      clear.disabled = next.disabled = moving || composing;
    }
    function warn(event) {
      if (!editor.value || leaving) return;
      event.preventDefault();
      event.returnValue = true;
    }
    editor.addEventListener('input', update);
    editor.addEventListener('compositionstart', () => { composing = true; update(); });
    editor.addEventListener('compositionend', () => { composing = false; update(); });
    clear.onclick = () => {
      if (composing || moving) return;
      editor.value = '';
      editor.focus();
      update();
    };
    next.onclick = async () => {
      if (!go || composing || moving) return;
      const value = editor.value;
      moving = editor.readOnly = true;
      update();
      try {
        if (!value) return go();
        hint.textContent = '正在核对本次登录…';
        const key = await keyFor('encrypt');
        const id = Array.from(crypto.getRandomValues(new Uint8Array(16)),
          n => n.toString(16).padStart(2, '0')).join('');
        const item = {id, until: Date.now() + ttl};
        const encrypted = await crypto.subtle.encrypt(params(item), key, bytes(value));
        if (!go || editor.value !== value) throw Error('draft changed');
        const data = JSON.stringify({...item, body: encode(new Uint8Array(encrypted))});
        sessionStorage.setItem(storage, data);
        if (sessionStorage.getItem(storage) !== data) throw Error('storage unavailable');
        leaving = true;
        go(id);
      } catch {
        leaving = moving = editor.readOnly = false;
        hint.textContent = '暂时无法带入，请重试，或先复制草稿再清空并进入聊天。';
        update();
        editor.focus();
        editor.select();
      }
    };
    window.addEventListener('beforeunload', warn);
    window.addEventListener('pagehide', () => { go = null; editor.value = ''; form.hidden = true; });
    globalThis.maimiWaitingDraft = {
      start() {
        form.hidden = false;
        update();
        requestAnimationFrame(() => {
          if (!document.hidden && !form.hidden && editor.getClientRects().length)
            globalThis.maimiEntryPhase?.('draft');
        });
      },
      ready(enter) {
        if (receipt) { enter(receipt[1]); return true; }
        if (!editor.value && !composing && document.activeElement !== editor) return false;
        go = enter;
        update();
        return true;
      },
      stop() {
        form.hidden = !editor.value && !receipt;
        if (!form.hidden) hint.textContent = receipt ? '本次登录已失效，原草稿无法跨登录恢复。' :
          '请先复制草稿。离开本页时会清除，重新登录后不会自动带入。';
        return !form.hidden;
      }
    };
  }

  // --- workspace only ---
  if (location.pathname === '/maimi/web/chat' && receipt) receive(receipt[1]);
  function receive(id) {
    let item;
    try {
      item = JSON.parse(sessionStorage.getItem(storage));
      if (item?.id === id) sessionStorage.removeItem(storage);
      if (item?.id !== id || !tag || !Number.isSafeInteger(item.until) ||
          item.until > Date.now() + ttl || typeof item.body !== 'string') item = null;
    } catch { item = null; }
    // The pinned company plugin supplies the native context. Never simulate
    // keystrokes, set contenteditable markup or submit through a transport.
    let sessions, closed = false, composing = false, dialog, bound, busy, timer;
    const attach = globalThis.__MEGMEET_ATTACH_CONNECTION_R90__;
    if (typeof attach === 'function') {
      globalThis.__MEGMEET_ATTACH_CONNECTION_R90__ = function (ctx) {
        const result = attach.call(this, ctx);
        if (!closed && ctx?.inject) ctx.inject(['conversation','sessions'], scope => {
          sessions = scope.get('sessions');
          scope.on('dispose', close);
        });
        return result;
      };
    }
    function target() {
      if (!sessions || composing || document.hidden || !globalThis.__MEGMEET_CLOUD_RECOVERY__?.readyForTyping?.()) return;
      const editors = document.querySelectorAll('[data-conversation-variant="main"][data-conversation-session] [data-composer-seat] [data-composer-input][role="textbox"][contenteditable="true"]');
      if (editors.length !== 1) return;
      const editor = editors[0];
      const main = editor.closest('[data-conversation-variant]');
      if (main.dataset.conversationVariant !== 'main' || !editor.getClientRects().length ||
          editor.closest('[hidden],[inert],[aria-hidden="true"],[aria-disabled="true"]')) return;
      const session = main.dataset.conversationSession;
      const ctx = session && sessions.scope(session);
      const input = ctx?.get('conversation')?.input.for(ctx);
      if (input?.editor?.getRootElement() !== editor || !input.editor.isEditable() || input.editor.isComposing()) return;
      const state = input.state.getSnapshot();
      const span = input.actions.captureInsertion();
      const empty = state.phase === 'plain' && state.draft === '' && state.attachmentIds.length === 0 &&
        !state.occurrences?.length && span.draftRev === state.draftRev && span.start === 0 && span.end === 0;
      const row = sessions.list?.getSnapshot()?.byId?.[session];
      const fresh = empty && state.draftRev === 0 && main.dataset.contentPhase === 'hero' &&
        row?.id === session && row.blank === true && !row.running && !row.promptAttempted &&
        row.origin !== 'subagent' && row.origin !== 'side';
      return {session, input, span, editor, empty, fresh};
    }
    function currentTarget() {
      try { return target(); } catch { /* A native component may still be mounting. */ }
    }
    function start() { composing = true; }
    function end() { composing = false; }
    function close() {
      closed = true;
      clearInterval(timer);
      dialog?.close();
      dialog?.remove();
      dialog = item = sessions = bound = null;
      document.removeEventListener('compositionstart', start, true);
      document.removeEventListener('compositionend', end, true);
    }
    function same(a, b) {
      return a?.empty && b?.empty && a.session === b.session && a.input === b.input &&
        a.editor === b.editor && a.span.draftRev === b.span.draftRev;
    }
    function render() {
      if (closed) return;
      dialog = document.createElement('dialog');
      dialog.setAttribute('aria-labelledby', 'draft-title');
      dialog.style.cssText = 'box-sizing:border-box;width:min(460px,calc(100vw - 32px));margin:auto;border:1px solid #819c9266;border-radius:18px;padding:22px;background:Canvas;color:CanvasText;color-scheme:light dark;box-shadow:0 18px 70px #0004;font:15px/1.6 system-ui,sans-serif';
      dialog.innerHTML = '<style>dialog[aria-labelledby="draft-title"] [hidden]{display:none!important}</style>' +
        '<strong id="draft-title">等候时写下的草稿</strong>' +
        '<textarea aria-label="草稿预览" readonly spellcheck="false" style="box-sizing:border-box;width:100%;margin:14px 0;padding:10px;border:1px solid #819c92;border-radius:10px;resize:vertical;min-height:90px;max-height:36vh;background:transparent;color:inherit;font:inherit"></textarea>' +
        '<p role="status" style="margin:0 0 18px"></p><div style="display:flex;gap:14px;justify-content:flex-end;flex-wrap:wrap">' +
        '<button type="button" style="padding:10px;color:inherit">取消</button>' +
        '<button type="button" style="padding:10px;color:inherit">选中文字</button>' +
        '<button type="button" style="padding:10px 16px;border-radius:10px;background:#00775f;color:white">填入当前对话</button></div>';
      const preview = dialog.querySelector('textarea'), hint = dialog.querySelector('p');
      const [cancel, select, apply] = dialog.querySelectorAll('button');
      cancel.onclick = close;
      dialog.oncancel = close;
      select.onclick = () => { preview.focus(); preview.select(); };
      let initial = true, revision = 0;
      const began = performance.now();
      function unavailable() {
        clearInterval(timer);
        preview.value = '';
        select.hidden = apply.hidden = preview.hidden = true;
        hint.textContent = '草稿已过期或本次带入已结束，当前对话未改动。';
        item = null;
      }
      function suspend() {
        revision++;
        initial = busy = false;
        preview.value = '';
        select.hidden = apply.hidden = preview.hidden = true;
        hint.textContent = '已隐藏草稿，返回后将重新核对本次登录。';
      }
      function check() {
        if (closed || document.hidden) return;
        if (!item || Date.now() >= item.until) return unavailable();
        if (busy) return;
        const current = currentTarget();
        if (current && !bound) bound = current;
        if (!preview.value) {
          if (apply.hidden && (current || performance.now() - began > 2500)) {
            void decrypt(initial && current?.fresh ? 'auto' : 'preview');
          }
          return;
        }
        apply.hidden = !same(bound, current);
        const message = !current ? '输入框暂未就绪。你可以先复制草稿。' :
          apply.hidden ? '已有草稿、附件或对话已变化，请复制上方文字。原内容会保留。' :
          '填入后仍可修改，确认后由你发送。';
        if (hint.textContent !== message) hint.textContent = message;
      }
      async function decrypt(mode) {
        if (busy || closed) return;
        const request = ++revision;
        initial = false;
        busy = apply.disabled = true;
        try {
          const key = await keyFor('decrypt');
          if (closed || request !== revision || !item) return;
          const plain = await crypto.subtle.decrypt(params(item), key, decode(item.body));
          if (closed || request !== revision || document.hidden) return;
          if (!item || Date.now() >= item.until) return unavailable();
          const text = new TextDecoder('utf-8', {fatal:true, ignoreBOM:true}).decode(plain);
          const current = currentTarget();
          if (same(bound, current) && (mode === 'confirm' || mode === 'auto' && current.fresh)) {
            if (current.input.actions.insertText(text, current.span)) {
              close();
              current.editor.focus({preventScroll:true});
              return;
            }
          }
          preview.value = text;
          preview.hidden = select.hidden = false;
          apply.textContent = '填入当前对话';
        } catch {
          if (closed || request !== revision) return;
          preview.value = '';
          preview.hidden = select.hidden = true;
          hint.textContent = '无法核对原登录或草稿，请在原登录中重试。未改动当前对话。';
          apply.textContent = '重新核对';
          apply.hidden = false;
        } finally {
          if (!closed && request === revision) { busy = apply.disabled = false; check(); }
        }
      }
      apply.onclick = () => void decrypt(preview.value ? 'confirm' : 'preview');
      preview.hidden = select.hidden = apply.hidden = true;
      hint.textContent = '正在核对草稿和当前对话…';
      document.body.append(dialog);
      dialog.showModal();
      const visibility = () => document.hidden ? suspend() : check();
      document.addEventListener('visibilitychange', visibility);
      dialog.addEventListener('close', () => document.removeEventListener('visibilitychange', visibility), {once:true});
      timer = setInterval(check, 200);
      check();
    }
    document.addEventListener('compositionstart', start, true);
    document.addEventListener('compositionend', end, true);
    window.addEventListener('pagehide', close, {once:true});
    window.addEventListener('maimi:web-session-ended', close, {once:true});
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', render, {once:true});
    else render();
  }
})();
