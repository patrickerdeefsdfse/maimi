// Only the version and an optional strictly enumerated device outcome leave the desktop. The grant binds
// the employee and device server-side; heartbeat deliberately does not emit DAU.
const VERSION = /^[A-Za-z0-9.+_-]{1,64}$/;
export function startDesktopTelemetry({version, getAuthorization, request,
  intervalMs=60_000, timeoutMs=5_000, setTimer=setTimeout, clearTimer=clearTimeout,
  now=Date.now, outcomes}={}) {
  if (!VERSION.test(version ?? '') || typeof getAuthorization !== 'function' || typeof request !== 'function') {
    throw Error('DESKTOP_TELEMETRY_ARGUMENTS');
  }
  if (!Number.isFinite(intervalMs) || intervalMs < 60_000 || !Number.isFinite(timeoutMs) || timeoutMs < 1_000 || timeoutMs > 10_000) {
    throw Error('DESKTOP_TELEMETRY_INTERVAL');
  }
  let stopped=false, timer, active, failures=0, lastStatus='scheduled';
  function schedule(delay) {
    if (stopped) return;
    timer=setTimer(tick,delay); timer?.unref?.();
  }
  async function tick() {
    timer=undefined;
    if (stopped || active) return;
    let auth;
    try { auth=getAuthorization(); } catch { lastStatus='awaiting_sign_in'; schedule(intervalMs); return; }
    if (!auth || typeof auth.token!=='string' || !auth.token || !Number.isFinite(auth.expiresAt) || auth.expiresAt<=now()) {
      lastStatus='awaiting_sign_in'; schedule(intervalMs); return;
    }
    const controller=new AbortController(); active=controller;
    const deadline=setTimer(()=>controller.abort(),timeoutMs); deadline?.unref?.();
    try {
      const event=outcomes?.peek();
      const send = body => request('/v1/desktop/auth/telemetry',{token:auth.token,body,signal:controller.signal});
      let reply;
      if (event) {
        try { reply=await send({version,outcome:event}); }
        catch (error) {
          if (![400,422].includes(error?.status)) throw error;
          reply={status:error.status};
        }
        if ([400,422].includes(reply?.status)) {
          // This event cannot be accepted by the current gateway. Let later events advance.
          outcomes.acknowledge(event.id);
          reply=await send({version});
        }
      } else reply=await send({version});
      if (reply?.status===200 && reply?.value?.status==='recorded') {
        if (event && reply.value.outcome_id===event.id) outcomes.acknowledge(event.id);
        failures=0; lastStatus='recorded';
      } else { failures++; lastStatus='unavailable'; }
    } catch { failures++; lastStatus=stopped?'stopped':'unavailable'; }
    finally {
      clearTimer(deadline); active=undefined;
      schedule(Math.min(intervalMs * 2**Math.min(failures,4),15*60_000));
    }
  }
  schedule(1_000);
  return Object.freeze({stop(){stopped=true; clearTimer(timer); active?.abort(); lastStatus='stopped';},
    status(){return {state:lastStatus,enabled:!stopped};}});
}
