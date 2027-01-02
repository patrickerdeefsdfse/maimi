'use strict';
const crypto = require('node:crypto');
const { GATEWAY, MODE } = require('./deployment.cjs');

// Only the fixed, anonymous capability GET may race. Login, renewal, model
// calls and streaming requests use exactly one verified transport per login.
const CAPABILITIES = '/v1/desktop/auth/session?capabilities=remembered-login-v1';
const LEGACY = [401, 403, 404, 405];
let selected;
function invalidLoginResponse() {
  return Object.assign(Error('登录服务返回格式无效。'), {code: 'DESKTOP_INVALID_RESPONSE'});
}
function loginProblem(error) {
  const tag = [error?.code, error?.cause?.code, error?.name, error?.message].join(' ');
  if (error?.message === 'COMPANY_LOGIN_EXPIRED') return 'expired';
  if (error?.status === 410 && error?.code === 'desktop_flow_unavailable') return 'expired';
  if (error?.code === 'DESKTOP_INVALID_RESPONSE') return 'login-service';
  if (error?.status === 407 || /PROXY|TUNNEL_CONNECTION/.test(tag)) return 'login-proxy';
  if (/CERT_|_CERT|_TLS|SSL_|SELF_SIGNED|UNABLE_TO_VERIFY/.test(tag)) return 'login-tls';
  if (/TIMEOUT|TIMED_OUT|TimeoutError/.test(tag)) return 'login-timeout';
  if (/ENOTFOUND|EAI_AGAIN|NAME_NOT_RESOLVED/.test(tag)) return 'login-dns';
  if (/DEVICE_(STORAGE|ENCRYPTION|DECRYPTION|RECORD)|EACCES|EPERM|ENOSPC|EROFS/.test(tag)) return 'login-storage';
  if (error?.status === 429) return 'login-limit';
  if (error?.status) return 'login-service';
  if (/ERR_CONNECTION|ERR_INTERNET_DISCONNECTED|ERR_NETWORK_CHANGED|ERR_ADDRESS_UNREACHABLE|fetch failed|ECONN|ENETUNREACH|EHOSTUNREACH/.test(tag)) return 'login-network';
  return 'unavailable';
}
async function readJson(response, signal) {
  try {
    const value = await response.json();
    signal?.throwIfAborted();
    return value;
  } catch (error) {
    signal?.throwIfAborted();
    if (error?.name === 'TimeoutError' || error?.name === 'AbortError') throw error;
    throw Object.assign(Error('登录服务返回格式无效。'), {status: response.status});
  }
}
async function prepareGateway(signal) {
  if (MODE !== 'company' || process.platform !== 'win32' || !process.versions.electron || process.type !== 'browser') return;
  signal?.throwIfAborted();
  const cancel = new AbortController();
  const deadline = AbortSignal.timeout(12000);
  const probeSignal = AbortSignal.any([cancel.signal, deadline, ...(signal ? [signal] : [])]);
  let legacy;
  // Retain only response metadata from this attempt. A rejected fetch can
  // contain arbitrary error fields and is never a source of HTTP diagnostics.
  const diagnostics = new WeakMap();
  function rejected(response) {
    const {status} = response;
    const error = Object.assign(Error('CAPABILITY_RESPONSE'), {status});
    if (Number.isInteger(status) && status >= 400 && status <= 599) {
      const detail = {status};
      const trace = response.headers.get('X-Maimi-Trace-Id');
      if (status !== 407 && typeof trace === 'string' && /^[a-f0-9]{32}$/.test(trace)) detail.trace = trace;
      diagnostics.set(error, detail);
    }
    return error;
  }
  async function probe(send) {
    const response = await send(GATEWAY + CAPABILITIES, { method: 'GET', signal: probeSignal,
      credentials: 'omit', redirect: 'error', cache: 'no-store' });
    if ((response.status !== 200 && !LEGACY.includes(response.status))
        || !/^application\/json\b/i.test(response.headers.get('content-type') || '')) {
      void response.body?.cancel().catch(() => {});
      throw rejected(response);
    }
    let v;
    try { v = await readJson(response, probeSignal); }
    catch (error) {
      if (probeSignal.aborted || error?.name === 'AbortError' || error?.name === 'TimeoutError') throw error;
      throw rejected(response);
    }
    if (response.status !== 200) {
      // An older gateway may protect /session. Prefer a protocol-aware
      // response on either path. HTML proxy prompts never qualify.
      if (typeof v?.detail === 'string' && v.detail.length > 0) legacy ??= send;
      throw rejected(response);
    }
    if (v?.protocol !== 1 || typeof v.remembered_login !== 'boolean') {
      throw Object.assign(Error('CAPABILITY_FORMAT'), {status: 200});
    }
    return {send, supportsRemembered: v.remembered_login};
  }
  const primary = probe(fetch);
  const system = async () => {
    // Give the existing path a short head start. Do not open a browser
    // partition or share its cookies, cache, credentials or custom protocols.
    const pause = require('node:timers/promises').setTimeout(300, null, {signal: probeSignal});
    const ready = await Promise.race([pause, primary.catch(() => null)]);
    if (ready) return ready;
    probeSignal.throwIfAborted();
    const network = require('electron').session.fromPartition('maimi-company-transport', {cache: false});
    return probe((url, options) => network.fetch(url, {...options, bypassCustomProtocolHandlers: true}));
  };
  try {
    const {send, supportsRemembered} = await Promise.any([primary, system()]);
    probeSignal.throwIfAborted();
    selected = send;
    return supportsRemembered;
  } catch (error) {
    signal?.throwIfAborted();
    const errors = error.errors || [error];
    if (legacy && !errors.some(e => e?.status && !LEGACY.includes(e.status))) {
      selected = legacy;
      return false;
    }
    const tags = errors.map(loginProblem);
    const category = ['login-limit','login-service','login-proxy','login-tls','login-dns','login-timeout','login-network']
      .find(tag => tags.includes(tag)) || (deadline.aborted ? 'login-timeout' : 'login-network');
    // Promise.any reports failures in input order. Keep the primary route on
    // ties, except that a legacy reply must not mask a current service failure.
    const matches = errors.filter((_, i) => tags[i] === category);
    const chosen = matches.find(e => !LEGACY.includes(e?.status)) ?? matches[0];
    throw Object.assign(Error(category), {name: 'CompanySignInError'}, diagnostics.get(chosen));
  } finally { cancel.abort(); }
}
async function gatewayFetch(url, options) {
  const endpoint = new URL(url);
  if (endpoint.origin !== GATEWAY || endpoint.username || endpoint.password) throw Error('GATEWAY_ORIGIN_NOT_ALLOWED');
  return (selected || fetch)(url, {...options, credentials: 'omit', redirect: 'error', cache: 'no-store'});
}

async function jsonRequest(path, { body, token, signal } = {}) {
  const timeout = AbortSignal.timeout(20000);
  const bounded = signal ? AbortSignal.any([signal, timeout]) : timeout;
  bounded.throwIfAborted();
  const response = await gatewayFetch(GATEWAY + path, {
    method: body === undefined ? 'GET' : 'POST', redirect: 'error', signal: bounded,
    headers: { ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(token ? { Authorization: 'Bearer ' + token } : {}) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const value = await readJson(response, bounded);
  if (!response.ok && response.status !== 202) {
    const error = Error('登录服务暂不可用，请稍后重试。');
    if (typeof value?.detail === 'string' && /^desktop_[a-z_]{1,80}$/.test(value.detail)) error.code = value.detail;
    const trace = response.headers?.get?.('X-Maimi-Trace-Id');
    if (typeof trace === 'string' && /^[a-f0-9]{32}$/.test(trace)) error.trace = trace;
    error.status = response.status; throw error;
  }
  return { status: response.status, value };
}

async function signIn(openBrowser, { signal, onStatus = () => {}, device } = {}) {
  const verifier = device?.verifier || crypto.randomBytes(32).toString('base64url');
  const instanceId = device?.instanceId || crypto.randomUUID();
  const challenge = crypto.createHash('sha256').update(verifier).digest('base64url');
  const started = Date.now();
  const { status: startStatus, value: flow } = await jsonRequest('/v1/desktop/auth/start', {
    body: { instance_id: instanceId, code_challenge: challenge, ...(device ? {remember_device: true} : {}) }, signal,
  });
  if (startStatus !== 200 || typeof flow?.browser_url !== 'string' || !URL.canParse(flow.browser_url))
    throw invalidLoginResponse();
  const browserUrl = new URL(flow.browser_url);
  if (browserUrl.origin !== GATEWAY || browserUrl.username || browserUrl.password
      || browserUrl.pathname !== '/v1/desktop/auth/authorize' || browserUrl.hash
      || typeof flow.flow_id !== 'string' || !flow.flow_id || !Number.isFinite(flow.expires_in)) {
    throw invalidLoginResponse();
  }
  if (!/^[A-F0-9]{4}-[A-F0-9]{4}$/.test(flow.verification_code)) throw invalidLoginResponse();
  // The server issued the flow before the user began checking the code.
  // A slow confirmation must not buy a second full polling window.
  const deadline = started + Math.min(flow.expires_in, 600) * 1000;
  signal?.throwIfAborted();
  if (Date.now() >= deadline) throw Error('COMPANY_LOGIN_EXPIRED');
  onStatus('请在系统浏览器完成登录。仅在浏览器与此处验证码一致时确认：' + flow.verification_code);
  const browser = new AbortController();
  try {
    const onReturn = await openBrowser(browserUrl.href, {
      verificationCode: flow.verification_code, expiresAt: deadline, canReopen: flow.browser_reopen === true,
      signal: signal ? AbortSignal.any([signal, browser.signal]) : browser.signal,
    });
    return await exchangeLogin({flow, instanceId, verifier, device, signal, deadline, onReturn});
  } finally {
    // Revoke the browser action on every terminal result, before the device
    // record, account selection or workspace is touched.
    browser.abort();
  }
}

async function exchangeLogin({flow, instanceId, verifier, device, signal, deadline, onReturn}) {
  while (Date.now() < deadline) {
    signal?.throwIfAborted();
    const { status, value } = await jsonRequest('/v1/desktop/auth/exchange', {
      body: { flow_id: flow.flow_id, instance_id: instanceId, code_verifier: verifier,
        ...(device ? {device_id: device.deviceId, resume_token: device.token, request_id: device.enrollmentId} : {}) }, signal,
    });
    if (status === 200) {
      if (typeof value?.token_type !== 'string' || value.token_type.toLowerCase() !== 'bearer' || typeof value.access_token !== 'string'
          || !value.access_token || !Number.isFinite(value.expires_in) || value.expires_in <= 0 || value.expires_in > 900
          || typeof value.user?.user_no !== 'string' || !value.user.user_no.trim()) {
        throw invalidLoginResponse();
      }
      return { token: value.access_token, expiresAt: Date.now() + value.expires_in * 1000,
        ...(value.renewal_supported === true ? { renewal: { instanceId, verifier } } : {}),
        ...(device && value.resume_supported === true ? {remembered: rememberedResult(value, device)} : {}),
        user: value.user, mode: MODE };
    }
    if (status !== 202 || value?.status !== 'pending') throw invalidLoginResponse();
    signal?.throwIfAborted();
    // Keep normal polling at one second. A single focus event may bring one
    // pending poll forward, never start a second exchange in parallel.
    await new Promise((resolve, reject) => {
      let unsubscribe, done = false;
      const earliest = performance.now() + 200;
      const finish = () => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        signal?.removeEventListener('abort', finish);
        unsubscribe?.();
        if (signal?.aborted) reject(signal.reason);
        else resolve();
      };
      let timer = setTimeout(finish, Math.min(1000, Math.max(0, deadline - Date.now())));
      signal?.addEventListener('abort', finish, { once: true });
      if (status === 202 && typeof onReturn === 'function') {
        unsubscribe = onReturn(() => {
          if (done || !onReturn) return;
          onReturn = undefined;
          clearTimeout(timer);
          timer = setTimeout(finish, Math.max(0, earliest - performance.now()));
        });
      }
    });
  }
  throw Error('COMPANY_LOGIN_EXPIRED');
}

function rememberedResult(value, device) {
  // Zero is the server's explicit until-revoked device grant. Access tokens
  // still carry their short finite expiry and rotate on every resume.
  if (value.device_id !== device.deviceId || !Number.isSafeInteger(value.device_expires_at)
      || value.device_expires_at < 0 || (value.device_expires_at !== 0
      && (value.device_expires_at * 1000 <= Date.now() || value.device_expires_at * 1000 > Date.now() + 31 * 86400000)))
    throw Error('设备登录返回无效。');
  return {deviceId: value.device_id, expiresAt: value.device_expires_at * 1000};
}

async function capabilities({signal} = {}) {
  try {
    const {value} = await jsonRequest(CAPABILITIES, {signal});
    return value.remembered_login === true && value.protocol === 1;
  } catch (error) {
    // Older servers protect session without knowing this capability query.
    // This unauthenticated discovery rejection does not invalidate a device.
    if (LEGACY.includes(error.status)) return false;
    throw error;
  }
}

async function resumeDevice(device, {signal} = {}) {
  if (!device.pending) throw Error('设备续登尚未准备。');
  const started = Date.now();
  const {value} = await jsonRequest('/v1/desktop/auth/renew', {signal, body: {
    kind: 'device_resume',
    device_id: device.deviceId, instance_id: device.instanceId, code_verifier: device.verifier,
    resume_token: device.token, next_resume_token: device.pending.nextToken, request_id: device.pending.requestId,
  }});
  if (value.token_type?.toLowerCase() !== 'bearer' || typeof value.access_token !== 'string' || !value.access_token
      || !Number.isInteger(value.expires_in) || value.expires_in <= 0 || value.expires_in > 900
      || typeof value.user?.user_no !== 'string' || !value.user.user_no.trim()
      || (device.user && (value.user.user_no !== device.user.user_no || value.user.account_no !== device.user.account_no)))
    throw Error('设备续登身份无效。');
  return {token: value.access_token, expiresAt: started + value.expires_in * 1000,
    renewal: {instanceId: device.instanceId, verifier: device.verifier},
    remembered: rememberedResult(value, device), user: value.user, mode: MODE};
}

async function revokeDevice(device, {signal} = {}) {
  const {value} = await jsonRequest('/v1/desktop/auth/logout', {signal, body: {
    kind: 'device_logout',
    device_id: device.deviceId, instance_id: device.instanceId, code_verifier: device.verifier, resume_token: device.token,
  }});
  if (value.revoked !== true) throw Error('设备退出尚未确认。');
}

async function signOut(auth, { timeout = 10000 } = {}) {
  if (!auth) return;
  await jsonRequest('/v1/desktop/auth/logout', { body: {}, token: auth.token,
    signal: AbortSignal.timeout(timeout) });
}

async function renewSession(auth, { signal } = {}) {
  if (!auth?.renewal) throw Error('当前登录不支持自动续期。');
  const started = Date.now();
  const { value } = await jsonRequest('/v1/desktop/auth/renew', {
    token: auth.token, signal, body: { instance_id: auth.renewal.instanceId, code_verifier: auth.renewal.verifier },
  });
  if (!Number.isInteger(value.expires_in) || value.expires_in <= 0 || value.expires_in > 900 ||
      value.user?.user_no !== auth.user.user_no || value.user?.account_no !== auth.user.account_no) {
    throw Error('登录续期返回无效。');
  }
  return started + value.expires_in * 1000;
}

// Proof-bound application renewal cannot outlive the original IAM lease. The
// same object is retained so active model/cloud bridges see the new deadline.
function createSessionExpiry({ onExpire, renew, now = Date.now, setTimer = setTimeout, clearTimer = clearTimeout }) {
  let current, timer, renewalAbort, renewing;
  function clear() {
    if (timer !== undefined) clearTimer(timer);
    renewalAbort?.abort(); renewalAbort = undefined; renewing = undefined;
    timer = undefined; current = undefined;
  }
  function check() {
    if (!current || now() < current.expiresAt) return false;
    const expired = current; clear(); onExpire(expired); return true;
  }
  function schedule() {
    if (!current) return;
    const remaining = current.expiresAt - now();
    const canRenew = typeof renew === 'function' && current.renewal;
    const wait = canRenew
      ? Math.min(remaining, remaining <= 30000 ? Math.max(1000, remaining - 10000) : Math.max(30000, remaining - 120000))
      : remaining;
    timer = setTimer(() => { timer = undefined; if (!check()) void refresh(); }, Math.max(0, Math.min(wait, 2147483647)));
  }
  async function refresh() {
    if (!current || check()) return;
    if (!current.renewal || typeof renew !== 'function') { schedule(); return; }
    if (renewing) return renewing;
    const target = current, controller = new AbortController(); renewalAbort = controller;
    if (timer !== undefined) clearTimer(timer);
    timer = setTimer(() => { timer = undefined; check(); }, Math.max(0, target.expiresAt - now()));
    const work = (async () => {
      try {
        const deadline = await renew(target, { signal: controller.signal });
        if (current === target && !controller.signal.aborted && target.expiresAt > now() &&
            Number.isFinite(deadline) && deadline > now() && deadline <= now() + 900000) {
          target.expiresAt = deadline;
        }
      } catch (error) {
        if (current === target && !controller.signal.aborted && [401, 403].includes(error.status)) {
          const denied = current; clear(); onExpire(denied); return;
        }
      } finally {
        if (current === target && !controller.signal.aborted) {
          renewalAbort = undefined; renewing = undefined;
          if (timer !== undefined) clearTimer(timer);
          timer = undefined; if (!check()) schedule();
        }
      }
    })();
    renewing = work; return work;
  }
  return { clear, check, refresh, arm(auth) {
    clear();
    if (!auth || !Number.isFinite(auth.expiresAt)) throw Error('登录有效期无效。');
    current = auth; if (!check()) schedule();
  } };
}

module.exports = { GATEWAY, prepareGateway, gatewayFetch, loginProblem, jsonRequest, signIn, signOut, renewSession, createSessionExpiry,
  capabilities, resumeDevice, revokeDevice };
