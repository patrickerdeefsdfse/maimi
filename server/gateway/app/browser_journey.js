// Measure only a same-tab portal entry. No user or request data crosses pages.
// A successful entry reuses a normal authenticated heartbeat. No tracking beacon.
(() => {
  'use strict';
  const key = 'maimi.portal.click.v1', handoff = 'maimi.portal.phases.v1';
  const ageLimit = 600000;
  const clock = () => Math.round(performance.timeOrigin + performance.now());
  let stamp = null, draft = null, opened = null, ready = null, held = false;
  let stopped = null, mode = '', login = false, outcome = 'none', sample;
  function valid(time) {
    const age = clock() - time;
    return Number.isSafeInteger(time) && time > 0 && age >= 0 && age <= ageLimit;
  }
  function take(name) {
    const raw = sessionStorage.getItem(name);
    sessionStorage.removeItem(name);
    return raw;
  }
  function finish(reason) {
    outcome = reason;
    stamp = null;
  }
  function phase(event, detail) {
    if (event === 'start' || event === 'arrive') {
      const nav = performance.getEntriesByType('navigation')[0];
      if (nav?.type !== 'navigate' || document.hidden || location.search) return;
      login = detail === true;
      if (event === 'start') {
        const time = Number(take(key));
        take(handoff);
        // Explicit IAM redirects may spend minutes outside the application.
        if (!valid(time) || (!login && Math.abs(performance.timeOrigin - time) > 5000)) return;
        stamp = time;
      } else {
        const raw = take(handoff);
        if (!raw || raw.length > 160) return;
        const data = JSON.parse(raw);
        if (!Array.isArray(data) || data.length !== 6 || !valid(data[0]) ||
            data[5] !== login || !['cold', 'resume'].includes(data[1]) ||
            typeof data[4] !== 'boolean' || !Number.isInteger(data[3]) || data[3] < 0 ||
            data[3] > clock() - data[0] || (data[2] !== null &&
            (!Number.isInteger(data[2]) || data[2] < 0 || data[2] > data[3]))) return;
        [stamp, mode, draft, opened, held] = data;
      }
      outcome = 'waiting';
      return;
    }
    if (stamp === null || document.hidden || !valid(stamp)) return;
    const ms = clock() - stamp;
    if (event === 'draft' && draft === null && opened === null) draft = ms;
    if (event === 'hold') held = true;
    if (event === 'iam') {
      sessionStorage.setItem(key, String(stamp));
      finish('iam');
    }
    if (event === 'cancel' || event === 'failure') {
      stopped = ms;
      finish(event);
    }
    if (event === 'admitted' || event === 'open') {
      // A cold first request can show up as a resume in the final poll.
      if (detail === 'cold' || (!mode && detail === 'resume')) mode = detail;
      if (event === 'open') opened = ms;
    }
    if (event === 'leave' && mode && opened !== null) {
      sessionStorage.setItem(handoff, JSON.stringify([stamp, mode, draft, opened, held, login]));
      finish('handoff');
    }
    if (event === 'ready' && mode && opened !== null && ms >= opened) {
      // A deliberate pause to finish typing is not backend latency.
      if (!held) ready = ms;
      sample = ['v1', login ? 'iam' : mode, draft ?? '-', opened, ready ?? '-'].join(',');
      finish(held ? 'held' : 'ready');
    }
  }
  globalThis.maimiEntryPhase = (event, detail) => {
    try { phase(event, detail); } catch { finish('unavailable'); }
  };
  globalThis.__MAIMI_ENTRY_PHASES__ = Object.freeze({
    getSnapshot: () => Object.freeze({mode, login, outcome, stopped_ms:stopped, draft_ms:draft, open_ms:opened, ready_ms:ready}),
  });
  globalThis.__MAIMI_TAKE_JOURNEY__ = () => {
    const result = sample;
    sample = undefined;
    return result;
  };
  document.addEventListener('visibilitychange', () => {
    if (document.hidden && stamp !== null) finish('hidden');
  });
  window.addEventListener('pagehide', () => { stamp = null; sample = undefined; });
})();
