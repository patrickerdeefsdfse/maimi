import {randomUUID} from 'node:crypto';
import {ewPageLink} from './ew-links.mjs';

export const EW_KEYS = new Set([
  'material-selection', 'material-alternatives', 'datasheet-assistant', 'bom-draft', 'bom-optimization',
  'enterprise-knowledge', 'knowledge-authoring', 'ew-case-search', 'component-compare', 'technical-research',
]);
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
    try { body = await bounded(req, 2 * 1024 * 1024 + 4096); } catch { return reply(res,400,{error:'INVALID_REQUEST'}); }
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
  if (listing) {
    if (!Array.isArray(value.items)) return reply(res,502,{error:'COMPANY_RESPONSE_INVALID'});
    const items = value.items.filter(item => EW_KEYS.has(item.plugin_key)).map(item => {
      if (!item.settings_url) return item;
      const url = ewPageLink(item.settings_url,gatewayOrigin,'credentials');
      return {...item,settings_url:url};
    });
    return reply(res,200,{items});
  }
  const draft = value.status === 'needs_confirmation' ? value : value.result;
  if (draft?.status === 'needs_confirmation') {
    const review = ewPageLink(draft.review_url,gatewayOrigin,'review/'+draft.draft_id);
    const list = ewPageLink(draft.review_list_url,gatewayOrigin,'reviews');
    if (!review || !list) return reply(res,502,{error:'COMPANY_RESPONSE_INVALID'});
    return reply(res,200,{status:'needs_confirmation',draft_id:draft.draft_id,review_url:review,review_list_url:list});
  }
  if (value.status!=='completed') return reply(res,502,{error:'COMPANY_RESPONSE_INVALID'});
  reply(res,200,value);
}
