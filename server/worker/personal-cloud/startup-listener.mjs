import http from 'node:http';
import {isManagedProviderReady} from './provider-readiness.mjs';

async function checkProviders(base,cookie,signal,request) {
  const response=await request(base+'/api/megmeet-cloud/provider-readiness',{
    headers:{Cookie:cookie},redirect:'error',signal});
  const state=await response.json();
  if(!response.ok || !isManagedProviderReady(state)) {
    const known=['provider_imports','history_provider','attachment_provider','workspace_provider','postgres_read'];
    const stage=known.includes(state?.stage)?state.stage:'unreported';
    throw Error('managed persistence providers are not ready: HTTP '+response.status+' stage '+stage);
  }
}

// Called only after the employee's catalog is active. The provider probe checks
// the adapters and reads a fixed PG sentinel, never the workspace being opened.
export async function openPrivateWorkspace({base,cookie,rpc,phase,request=fetch}) {
  phase('WORKSPACE_CREATE');
  const controller=new AbortController();
  const timeout=AbortSignal.timeout(14000);
  const signal=AbortSignal.any([controller.signal,timeout]);
  // Observe errors immediately but report workspace failures first, as before.
  const probe=checkProviders(base,cookie,signal,request).catch(error=>({error}));
  let opened;
  try {
    opened=(await rpc('workspace/create',{path:'/workspace'})).workspace;
    if(opened.title!=='云端工作区') {
      phase('WORKSPACE_RENAME');
      await rpc('workspace/rename',{workspaceId:opened.workspaceId,title:'云端工作区'});
    }
  } catch(error) {
    controller.abort();
    await probe;
    throw error;
  }
  // This phase now measures only the unhidden wait for persistence. A slow
  // workspace must not use a successful observation past its probe window.
  phase('PERSISTENCE_PROVIDERS');
  const failed=await probe;
  if(failed)throw failed.error;
  if(timeout.aborted)await checkProviders(base,cookie,AbortSignal.timeout(14000),request);
  return opened.workspaceId;
}

// Let Kubernetes establish the Service route during native bootstrap. Only the
// manager's authenticated readiness request may wait. User traffic cannot run.
export function startListener(authorized, port = 3084, host = '0.0.0.0') {
  const waiting = new Set();
  let dispatch;
  const unavailable = res => {
    res.writeHead(503, {'Cache-Control': 'no-store', Connection: 'close'});
    res.end();
  };
  const server = http.createServer((req, res) => {
    if (dispatch) return dispatch(req, res);
    if (req.method !== 'GET' || req.url !== '/__cloud/ready' ||
        !authorized(req) || waiting.size >= 4) return unavailable(res);
    const finish = () => {
      clearTimeout(timer);
      waiting.delete(proceed);
      res.off('close', finish);
    };
    const proceed = () => {
      finish();
      if (!res.destroyed) dispatch(req, res);
    };
    const timer = setTimeout(() => { finish(); unavailable(res); }, 3500);
    res.once('close', finish);
    waiting.add(proceed);
  });
  // Until native activation there is no Upgrade handler. Node closes upgrades.
  server.listen(port, host);
  return {server, activate(handler) {
    if (dispatch) throw new Error('STARTUP_ALREADY_ACTIVATED');
    dispatch = handler;
    for (const proceed of waiting) proceed();
  }};
}
