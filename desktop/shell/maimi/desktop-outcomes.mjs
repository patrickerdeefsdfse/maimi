import { randomUUID } from 'node:crypto';
import { lstatSync, readFileSync, renameSync, unlinkSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const WEEK = 7 * 86400;
const LIMIT = 32;
const RELEASE = /^(?:0|[1-9]\d{0,8})(?:\.(?:0|[1-9]\d{0,8})){2}$/;
const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const KINDS = new Set(['runtime_main','runtime_host','runtime_renderer','update_check','update_download','update_install','installed']);
const REASONS = new Set(['unknown','network','disk','integrity','none']);

function fresh(at, now) {
  return Number.isInteger(at) && at > now - WEEK && at <= now;
}

function valid(event, now) {
  return event && Object.keys(event).sort().join(',') === 'at,id,kind,reason,version'
    && ID.test(event.id) && RELEASE.test(event.version) && KINDS.has(event.kind)
    && REASONS.has(event.reason) && fresh(event.at, now)
    && (event.kind === 'installed') === (event.reason === 'none');
}

function reasonFor(error) {
  const code = typeof error?.code === 'string' ? error.code : '';
  const message = typeof error === 'string' ? error : typeof error?.message === 'string' ? error.message : '';
  const hint = (code + ' ' + message.slice(0, 1024)).toUpperCase();
  if (/ENOSPC|DISK_FULL|NOT ENOUGH (DISK )?SPACE|ACCESS_DENIED|EACCES|EPERM/.test(hint)) return 'disk';
  if (/CHECKSUM|HASH MISMATCH|SIGNATURE INVALID|SIGNATURE VERIFICATION|INTEGRITY/.test(hint)) return 'integrity';
  if (/ETIMEDOUT|ENOTFOUND|ECONNREFUSED|ECONNRESET|ERR_INTERNET_DISCONNECTED|ERR_NETWORK|ERR_CONNECTION|NETWORK IS UNREACHABLE/.test(hint)) return 'network';
  return 'unknown';
}

// Instantiated once in Electron's single-instance main process, shared with the
// company session's heartbeat. Delivery is best effort and cannot block startup.
export function openDesktopOutcomes(directory, version, {clock = Date.now} = {}) {
  if (!RELEASE.test(version)) return undefined;
  const file = join(directory, 'desktop-outcomes-v1.json');
  const now = () => Math.floor(clock() / 1000);
  let events = [];
  let pending = null;
  try {
    const stat = lstatSync(file);
    if (stat.isFile() && stat.size <= 16384) {
      const doc = JSON.parse(readFileSync(file, 'utf8'));
      events = Array.isArray(doc.events) ? doc.events.filter(e => valid(e, now())).slice(-LIMIT) : [];
      const p = doc.pending;
      if (p && typeof p.from==='string' && typeof p.to==='string' && RELEASE.test(p.from) && RELEASE.test(p.to) && p.from !== p.to && fresh(p.at, now())) {
        pending = {from:p.from, to:p.to, at:p.at, notified:p.notified===true};
      }
    }
  } catch { /* First launch or an unreadable queue. */ }

  function persist() {
    const tmp = file + '.' + randomUUID() + '.tmp';
    try {
      writeFileSync(tmp, JSON.stringify({events,pending}), {flag:'wx',mode:0o600});
      renameSync(tmp,file);
    } catch {
      try { unlinkSync(tmp); } catch { /* No temporary file was created. */ }
    }
  }
  function record(kind, reason) {
    const t = now();
    events = events.filter(e => valid(e,t)).slice(-(LIMIT-1));
    events.push({id:randomUUID(),kind,reason,version,at:t});
    persist();
  }
  if (pending && pending.to === version) {
    pending = null;
    record('installed','none');
  } else if (pending && pending.from !== version) {
    pending = null;
    persist();
  }
  // Only a previous launch can be unresolved. Keep the receipt so that a
  // delayed successful installer still confirms on the target's first launch.
  const previous = pending;
  return Object.freeze({
    version,
    pendingTarget() {
      if (!previous || previous !== pending || previous.notified || !fresh(previous.at,now())) return;
      previous.notified = true;
      persist();
      return previous.to;
    },
    peek() { return events.find(e => valid(e,now())); },
    acknowledge(id) { events = events.filter(e => e.id !== id); persist(); },
    fatal(source,error) {
      const kind = source === 'host' ? 'runtime_host'
        : source === 'renderer' || source === 'web-boot' ? 'runtime_renderer' : 'runtime_main';
      record(kind,reasonFor(error));
    },
    updateError(state) {
      const operation = state.failedOperation === 'configuration' ? 'check' : state.failedOperation;
      if (!['check','download','install'].includes(operation)) return;
      if (operation === 'install') pending = null;
      record('update_' + operation, state.downloadFailure ? 'disk' : reasonFor(state.message));
    },
    armInstall(target) {
      if (!RELEASE.test(target) || target === version) return;
      pending = {from:version,to:target,at:now()};
      persist();
    },
  });
}

let shared;
export function initializeDesktopOutcomes(directory, version) {
  return shared ??= openDesktopOutcomes(directory,version);
}
export function activeDesktopOutcomes() { return shared; }
