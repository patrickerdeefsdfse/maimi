import {randomUUID} from 'node:crypto';
import {ewPageLink} from './ew-links.mjs';

export const EW_KEYS = new Set([
  'material-selection', 'material-alternatives', 'datasheet-assistant', 'bom-draft', 'bom-optimization',
  'enterprise-knowledge', 'knowledge-authoring', 'ew-case-search', 'component-compare', 'technical-research',
]);
const catalog = '/v1/ew/catalog', invoke = '/v1/ew/invoke';
export function isEwRoute(path) { return path === catalog || path === invoke; }

// Proxy error bodies can include upstream diagnostics. Send only local messages to tools.
const materialTlsNote = '本轮物料信息未经 EW 核验，请停止重复调用，待管理员修复后再查询。无需更换账号或密钥，请勿探测凭据。';
const failures = new Map([
  ['ew_material_tls_expired',[502,'EW 物料服务的 HTTPS 证书已过期。' + materialTlsNote]],
  ['ew_material_tls_invalid',[502,'EW 物料服务的 HTTPS 证书校验失败。' + materialTlsNote]],
  ['ew_login_unverified',[403,'EW 未确认当前工号的物料访问身份。首次使用请先在 EW 开通，已开通请联系管理员核对物料接口。']],
  ['ew_login_expired',[401,'无法确认当前登录身份，请重新登录麦米。']],
  ['ew_result_changed',[409,'当前页已变化，请移除续查参数后重新查询这一页。']],
  ['ew_result_too_large',[413,'结果过大，请缩小查询范围。']],
  ['ew_repo_denied',[403,'该知识库当前不在允许检索的公共库范围。']],
  ['ew_user_key_missing',[409,'请在麦米的「EW 个人密钥」中绑定这个平台的 API Key。']],
  ['ew_user_key_invalid',[409,'当前绑定的 EW 密钥无效，请在「EW 个人密钥」中核对平台及有效期。']],
]);
const statusMessages = new Map([
  [400,'查询或草稿参数有误，请核对后重试。'], [401,'请重新登录麦米。'],
  [403,'当前账号没有执行此操作的权限。'], [404,'未找到对应资料或操作。'],
  [409,'授权或资料状态已变化，请核对后再操作。'], [413,'内容过多，请缩小范围或分批处理。'],
  [429,'请求过于频繁，请稍后重试。'], [504,'企业查询超时，请稍后重试。'],
]);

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
  if (!response.ok) {
    void response.body?.cancel().catch(() => {});
    signal.throwIfAborted();
    if (!await sameSession()) return reply(res,401,{error:'COMPANY_SESSION_CHANGED'});
    const known = !listing && failures.get(response.headers.get('X-Maimi-EW-Error'));
    const detail = known && known[0] === response.status ? known[1] :
      statusMessages.get(response.status) ?? '企业查询暂不可用，请稍后重试。';
    return reply(res,response.status,{detail});
  }
  const value = await bounded(response.body, 2 * 1024 * 1024);
  signal.throwIfAborted();
  if (!await sameSession()) return reply(res,401,{error:'COMPANY_SESSION_CHANGED'});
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
