import {randomUUID} from 'node:crypto';

export const EW_KEYS = new Set(['material-selection', 'enterprise-knowledge']);
const catalog = '/v1/ew/catalog', invoke = '/v1/ew/invoke';
export function isEwRoute(path) { return path === catalog || path === invoke; }

function reply(res, status, value) {
  res.writeHead(status, {'content-type':'application/json', 'cache-control':'no-store'});
  res.end(JSON.stringify(value));
}
async function bounded(stream, limit) {
  const parts = [];
  let size = 0;
  if (stream) for await (const part of stream) {
    size += part.length;
    if (size > limit) throw Error('size');
    parts.push(part);
  }
  return JSON.parse(Buffer.concat(parts).toString('utf8'));
}

export async function forwardEw({req,res,owner,getAuthorization,gatewayOrigin,fetchImpl,signal}) {
  const listing = req.url === catalog;
  if (req.method !== (listing ? 'GET' : 'POST')) return reply(res,405,{error:'METHOD_NOT_ALLOWED'});
  const sameSession = async () => {
    const now = await getAuthorization();
    return now?.owner === owner.owner && now.token === owner.token && now.generation === owner.generation && now.expiresAt > Date.now();
  };
  let payload;
  if (!listing) {
    let body;
    try { body = await bounded(req, 24576); } catch { return reply(res,400,{error:'INVALID_REQUEST'}); }
    if (!body || Object.keys(body).sort().join(',') !== 'action,arguments,connector' ||
        !EW_KEYS.has(body.connector) || !/^[a-z_]{1,50}$/.test(body.action) ||
        !body.arguments || typeof body.arguments !== 'object' || Array.isArray(body.arguments)) return reply(res,400,{error:'INVALID_REQUEST'});
    payload = JSON.stringify({...body,request_id:randomUUID()});
  }
  if (!await sameSession()) return reply(res,401,{error:'COMPANY_SESSION_CHANGED'});
  const response = await fetchImpl(gatewayOrigin + (listing ? '/v1/connectors/catalog' : '/v1/connectors/invoke'), {
    method:req.method, redirect:'error', signal, headers:{authorization:'Bearer '+owner.token,'content-type':'application/json'}, body:payload,
  });
  const value = await bounded(response.body, 2 * 1024 * 1024);
  signal.throwIfAborted();
  if (!await sameSession()) return reply(res,401,{error:'COMPANY_SESSION_CHANGED'});
  if (!response.ok) {
    const detail = typeof value.detail==='string' && value.detail.length<=140 ? value.detail : '企业查询暂不可用';
    return reply(res,response.status,{detail});
  }
  if (listing) return reply(res,200,{items:value.items.filter(item => EW_KEYS.has(item.plugin_key))});
  if (value.status!=='completed') return reply(res,502,{error:'COMPANY_RESPONSE_INVALID'});
  reply(res,200,value);
}
