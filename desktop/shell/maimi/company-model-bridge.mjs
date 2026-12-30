import http from 'node:http';
import crypto from 'node:crypto';
import {forwardEw, isEwRoute} from './ew-bridge.mjs';
import {companyModelDescription} from './company-model-description.mjs';
import {createCompletionGuard, emptyResponse, interruptedResponse, modelAdvice, modelFailure} from './company-model-response.mjs';
import {localAdvice} from './company-model-advice.mjs';

const MAX_BODY = 16 * 1024 * 1024;
function deny(res, status, code) {
  res.writeHead(status, { 'content-type': 'application/json', 'cache-control': 'no-store' });
  res.end(JSON.stringify({error:{code,message:localAdvice[code]}}));
}
function active(auth) {
  return auth && typeof auth.token === 'string' && auth.token.length > 0 && typeof auth.owner === 'string' && auth.owner.length > 0 && Number.isSafeInteger(auth.generation) && auth.expiresAt > Date.now() && Array.isArray(auth.models) && auth.models.every(x => typeof x.id === 'string');
}

/** Parent-process credential boundary: the native Host sees only an ephemeral
 * loopback capability. Company access tokens stay in getAuthorization(). */
export async function createCompanyModelBridge({ getAuthorization, gatewayOrigin, testOnly = false, fetchImpl = fetch }) {
  const gateway = new URL(gatewayOrigin);
  const loopback = gateway.protocol === 'http:' && gateway.hostname === '127.0.0.1' && !!gateway.port;
  if (gateway.origin !== gatewayOrigin || gateway.username || gateway.password || !(gatewayOrigin === 'https://desktop-gateway.example.invalid' || testOnly && loopback)) throw Error('GATEWAY_ORIGIN_NOT_ALLOWED');
  if (typeof getAuthorization !== 'function') throw Error('AUTHORIZATION_CALLBACK_REQUIRED');
  const token = crypto.randomBytes(32).toString('base64url');
  const requests = new Set();
  let closed = false;
  let closing;
  const server = http.createServer(async (req, res) => {
    if (closed || req.headers.authorization !== `Bearer ${token}` || req.headers.origin) return deny(res, 401, 'BRIDGE_AUTH_REQUIRED');
    const search=req.url==='/v1/web-search';
    const ew = isEwRoute(req.url);
    if (!ew && !search && req.url !== '/v1/models' && req.url !== '/v1/chat/completions') return deny(res, 404, 'NOT_FOUND');
    let owner;
    try { owner = await getAuthorization(); }
    catch { return deny(res, 401, 'COMPANY_SESSION_UNAVAILABLE'); }
    if (!active(owner)) return deny(res, 401, 'COMPANY_SESSION_EXPIRED');
    // Freeze this request's identity even when the parent renews a mutable object.
    // Copy capability arrays as well. A refreshed catalogue may reuse the
    // same model row and mutate its modalities during a lengthy upload.
    owner={...owner,models:owner.models.map(companyModelDescription)};
    if (ew) {
      const controller = new AbortController();
      requests.add(controller);
      res.once('close', () => controller.abort());
      try {
        await forwardEw({req, res, owner, getAuthorization, gatewayOrigin, fetchImpl,
          signal: AbortSignal.any([controller.signal, AbortSignal.timeout(20000)])});
      } catch { if (!res.headersSent) deny(res, 502, 'COMPANY_CONNECTOR_UNAVAILABLE'); }
      finally { requests.delete(controller); }
      return;
    }
    if (req.url === '/v1/models') {
      if (req.method !== 'GET') return deny(res, 405, 'METHOD_NOT_ALLOWED');
      res.writeHead(200, {'content-type':'application/json','cache-control':'no-store'});
      return res.end(JSON.stringify({data:owner.models.map(model=>({...model,object:'model'}))}));
    }
    if (req.method !== 'POST') return deny(res, 405, 'METHOD_NOT_ALLOWED');
    const controller = new AbortController(); requests.add(controller);
    // Limit uploading the input independently. Once forwarded, the time limit
    // measures silence between upstream chunks, including reasoning events.
    const inputDeadline = setTimeout(()=>req.destroy(), 120000);inputDeadline.unref();
    let idle, streaming = false;
    req.on('aborted', ()=>controller.abort());res.on('close',()=>controller.abort());
    try {
      const chunks=[];let size=0;
      for await (const part of req) {
        size+=part.length;
        if (search && size>4096) return deny(res,413,'REQUEST_TOO_LARGE');
        // Consume the rest of a large local upload without retaining it. An
        // early socket reset can mask the actionable error on the client.
        if (size<=MAX_BODY) chunks.push(part);
      }
      clearTimeout(inputDeadline);
      if (size>MAX_BODY) return modelFailure(res,413);
      const bytes=chunks.length===1?chunks[0]:Buffer.concat(chunks,size);let body;
      try {body=JSON.parse(bytes);} catch {deny(res,400,'INVALID_JSON');return;}
      if (search) {
        if(typeof body?.query!=='string'||!body.query.trim()||body.query.length>400||/[\u0000-\u001f]/u.test(body.query)||Object.keys(body).some(k=>k!=='query')) {deny(res,400,'INVALID_SEARCH_QUERY');return;}
      } else if (!body || !owner.models.some(x=>x.id===body.model)) {deny(res,403,'MODEL_NOT_AUTHORIZED');return;}
      const stream=body.stream;
      const current=await getAuthorization();
      if (!active(current) || current.owner!==owner.owner || current.generation!==owner.generation || current.token!==owner.token) {deny(res,401,'COMPANY_SESSION_CHANGED');return;}
      if (!search) {
        const selected=current.models.find(row=>row.id===body.model);
        if (!selected) return modelFailure(res,403);
        const withImage=Array.isArray(body.messages) && body.messages.some(message=>
          Array.isArray(message?.content) && message.content.some(item=>
            item?.type==='image_url'||item?.type==='input_image'||item?.type==='image'));
        if (withImage && [selected,owner.models.find(row=>row.id===body.model)].some(row=>
          companyModelDescription(row).inputModalities?.length===1)) {
          return modelFailure(res,422,undefined,'当前模型仅支持文字，请选择支持图片的模型。');
        }
      }
      idle=setTimeout(()=>controller.abort(),300000);idle.unref();
      const route=search?'/v1/connectors/invoke':'/v1/personal-model/chat/completions';
      const payload=search?JSON.stringify({connector:'web-search',action:'web_search',request_id:crypto.randomUUID(),arguments:{query:body.query.trim(),count:5}}):bytes;
      const response=await fetchImpl(gatewayOrigin+route,{method:'POST',headers:{authorization:`Bearer ${owner.token}`,'content-type':'application/json'},body:payload,signal:controller.signal,redirect:'error'});
      idle.refresh();
      const after=await getAuthorization();
      if (!active(after)||after.owner!==owner.owner||after.generation!==owner.generation||after.token!==owner.token) {controller.abort();deny(res,401,'COMPANY_SESSION_CHANGED');return;}
      if (!response.ok) {
        // The status and retry headers are final. A slow upstream teardown
        // must not delay the local error or turn a rate limit into a 502.
        const advice = search ? undefined : await modelAdvice(response);
        if (!response.body?.locked) void response.body?.cancel().catch(()=>{});
        const status=response.status>=400&&response.status<=599?response.status:502;
        return search ? deny(res,status,'COMPANY_SEARCH_FAILED') : modelFailure(res,status,response.headers,advice);
      }
      const guard=search ? undefined : createCompletionGuard(stream,{requireFinish:true});
      const start=()=>res.writeHead(response.status,{'content-type':stream?'text/event-stream':'application/json','cache-control':'no-store'});
      if (stream || search) start();
      // The desktop adapter can start listening as soon as the gateway and
      // session checks pass, even while the first complete SSE event is pending.
      if (stream && response.body) { res.flushHeaders(); streaming=true; }
      if(response.body)for await(const part of response.body){
        idle.refresh();
        const state=await getAuthorization();
        if(!active(state)||state.owner!==owner.owner||state.generation!==owner.generation||state.token!==owner.token){controller.abort();res.destroy();return;}
        const output=guard ? guard(part) : part;
        if (output===null) { controller.abort(); return emptyResponse(res,stream); }
        if (!output.length) continue;
        if (!res.headersSent) start();
        if (!res.write(output)) await new Promise((resolve,reject)=>{
          const drained=()=>{res.off('close',closed);resolve();};
          const closed=()=>{res.off('drain',drained);reject(Error('CLOSED'));};
          res.once('drain',drained);res.once('close',closed);
        });
      }
      const tail=guard?.();
      if (tail===null) { controller.abort(); return emptyResponse(res,stream); }
      if (tail) {
        const state=await getAuthorization();
        if(!active(state)||state.owner!==owner.owner||state.generation!==owner.generation||state.token!==owner.token){controller.abort();res.destroy();return;}
      }
      if (!res.headersSent) start();
      res.end(tail);
    } catch {
      if (closed || res.destroyed || res.writableEnded) return;
      if (!res.headersSent) deny(res,502,'COMPANY_MODEL_UNAVAILABLE');
      else if (streaming) interruptedResponse(res);
      else res.destroy();
    }
    finally {clearTimeout(inputDeadline);clearTimeout(idle);requests.delete(controller);}
  });
  await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(0,'127.0.0.1',resolve);});
  const address=server.address();
  return { origin:`http://127.0.0.1:${address.port}`, capability:token, close:()=>closing??=(async()=>{closed=true;for(const request of requests)request.abort();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));})() };
}
