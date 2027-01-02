/* Distinguish a fresh IAM return from an ordinary authenticated workspace entry. */
globalThis.maimiLoginEditorHandoff = (() => {
  let start = null;
  const key = 'maimi.iam.editor.start.v1';
  try {
    sessionStorage.removeItem(key);
    const iam = location.hash === '#maimi-workspace-return';
    if (document.hidden || location.pathname !== '/maimi/web/' || location.search ||
        (!iam && location.hash)) return () => '';
    globalThis.maimiEntryPhase?.('start', iam);
    if (iam) history.replaceState(history.state, '', location.pathname);
    const nav = performance.getEntriesByType('navigation')[0];
    if (nav?.type !== 'navigate' || !(nav.responseStart > 0)) return () => '';
    start = performance.timeOrigin + nav.responseStart;
    document.addEventListener('visibilitychange', () => { if (document.hidden) start = null; });
    return () => {
      if (document.hidden || start === null) return '';
      try { sessionStorage.setItem(key, String(start)); } catch { return ''; }
      globalThis.maimiEntryPhase?.('leave');
      start = null;
      return iam ? '#maimi-editor-sample' : '#maimi-workspace-sample';
    };
  } catch { return () => ''; }
})();
