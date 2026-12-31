import { deny } from './search-permits.mjs';

const SAFE_CODES = new Set(['SEARCH_AUTH_REQUIRED', 'SEARCH_SCOPE_REVOKED', 'SEARCH_SELECTION_CHANGED', 'SEARCH_NOT_SELECTED',
  'SEARCH_MODEL_UNAVAILABLE_FOR_ACCOUNT', 'SEARCH_UPSTREAM_UNSUPPORTED', 'SEARCH_UPSTREAM_UNAVAILABLE', 'SEARCH_RESPONSE_INVALID',
  'SEARCH_TIMEOUT', 'SEARCH_BUSY', 'SEARCH_REQUEST_INVALID', 'SEARCH_REPLAY', 'SEARCH_NO_RESULT', 'SEARCH_UNAVAILABLE']);
export const safeSearchCode = code => SAFE_CODES.has(code) ? code : 'SEARCH_SCOPE_REVOKED';
const message = code => ({ error: { message: code }, code });
const sameKeys = (value, keys) => value && !Array.isArray(value) && Object.keys(value).sort().join(',') === keys;
function validateMessages(value) {
  const prefix = 'Perform a web search for the query: ';
  // rc5 official Messages search adds only the fixed thinking-disabled field.
  // Retain the accepted old wire shape for already-running older workers.
  const allowedShape = sameKeys(value, 'max_tokens,messages,model,tools')
    || (sameKeys(value, 'max_tokens,messages,model,thinking,tools')
        && sameKeys(value.thinking, 'type') && value.thinking.type === 'disabled');
  if (!allowedShape || value.model !== 'deepseek-v4.1-flash'
      || value.max_tokens !== 2048 || !Array.isArray(value.messages) || value.messages.length !== 1
      || !sameKeys(value.messages[0], 'content,role') || value.messages[0].role !== 'user'
      || !Array.isArray(value.messages[0].content) || value.messages[0].content.length !== 1
      || !sameKeys(value.messages[0].content[0], 'text,type') || value.messages[0].content[0].type !== 'text'
      || typeof value.messages[0].content[0].text !== 'string' || !value.messages[0].content[0].text.startsWith(prefix)
      || !Array.isArray(value.tools) || value.tools.length !== 1 || !sameKeys(value.tools[0], 'max_uses,name,type')
      || value.tools[0].type !== 'web_search_20250305' || value.tools[0].name !== 'web_search' || value.tools[0].max_uses !== 1)
    deny('SEARCH_REQUEST_INVALID', 400);
  const query = value.messages[0].content[0].text.slice(prefix.length);
  if (!query.trim() || query.length > 400) deny('SEARCH_REQUEST_INVALID', 400);
}

async function body(req) {
  let size = 0; const chunks = [];
  for await (const chunk of req) { size += chunk.length; if (size > 8192) deny('SEARCH_REQUEST_INVALID', 400); chunks.push(chunk); }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')); } catch { deny('SEARCH_REQUEST_INVALID', 400); }
}

export function createSearchLoopback({ permits, remote, enter = () => () => {} }) {
  async function handle(req, res) {
    let permit, finish = () => {}, abort;
    const reply = (status, value) => { if (!res.headersSent && !res.destroyed) { res.writeHead(status,
      { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }); res.end(JSON.stringify(value)); } };
    try {
      if (req.method !== 'POST' || !['/__megmeet/search/messages', '/__megmeet/search/decision'].includes(req.url))
        deny('SEARCH_REQUEST_INVALID', 404);
      const token = req.headers.authorization?.startsWith('Bearer ') ? req.headers.authorization.slice(7) : '';
      permit = await permits.get(token);
      const value = await body(req); await permits.verify(permit);
      if (req.url === '/__megmeet/search/decision') {
        if (!sameKeys(value, '')) deny('SEARCH_REQUEST_INVALID', 400);
        reply(200, { code: permit.lastCode }); return;
      }
      if (permit.messagesUsed) deny('SEARCH_REPLAY', 409);
      validateMessages(value);
      permit.messagesUsed = true;
      abort = new AbortController(); req.once('aborted', () => abort.abort());
      res.once('close', () => { if (!res.writableFinished) abort.abort(); });
      const signal = AbortSignal.any([permit.controller.signal, abort.signal, AbortSignal.timeout(70000)]);
      finish = enter({ work: true, task: permit.task });
      const result = await remote('messages', { native_session_id: permit.scope.rootSessionId,
        invocation_id: permit.id, body: value }, { lease: permit.lease, signal });
      signal.throwIfAborted(); await permits.verify(permit);
      reply(200, result);
    } catch (error) {
      const code = safeSearchCode(error?.code);
      if (permit && req.url === '/__megmeet/search/messages') permit.lastCode = code;
      reply(Number.isInteger(error?.status) ? error.status : 403, message(code));
    } finally { finish(); }
  }
  return { handle };
}
