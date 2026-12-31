// Product composition around the unmodified, pinned official provider.
// The credential is a short-lived private bridge ticket, never a TokenKey key.
const TICKET = /^mst_[A-Za-z0-9_-]{43}$/;
const stop = (code) => { throw Object.assign(Error(code), { code }); };

async function json(response, maximum = 128 * 1024) {
  let size = 0; const chunks = [];
  for await (const chunk of response.body || []) {
    size += chunk.byteLength; if (size > maximum) { await response.body?.cancel().catch(() => {}); stop('WEB_RESPONSE_TOO_LARGE'); }
    chunks.push(Buffer.from(chunk));
  }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')); } catch { stop('WEB_RESPONSE_INVALID'); }
}

export function createOfficialFirstSearch({ DeepSeekSearchProvider, endpoint, acquireScope, releaseScope,
  recordRequest, recordOutcome = () => {}, fetchImpl = fetch }) {
  const base = new URL(endpoint);
  if (base.protocol !== 'http:' || base.hostname !== '127.0.0.1' || !base.port
      || base.pathname !== '/__megmeet/search' || base.search || base.hash || base.username || base.password)
    stop('SEARCH_PRIVATE_ENDPOINT_REQUIRED');
  return { id: 'megmeet-gateway', available: () => true,
    async search(request, callerSignal) {
      if (typeof request?.query !== 'string' || !request.query.trim() || request.query.length > 400
          || (request.maxResults !== undefined && (!Number.isInteger(request.maxResults) || request.maxResults < 1 || request.maxResults > 10)))
        stop('WEB_ARGUMENTS_INVALID');
      const signal = AbortSignal.any([callerSignal, AbortSignal.timeout(85000)].filter(Boolean));
      signal.throwIfAborted();
      const ticket = await acquireScope();
      if (!TICKET.test(ticket || '')) stop('SEARCH_NATIVE_SCOPE_REQUIRED');
      const decision = async () => {
        signal.throwIfAborted();
        const response = await fetchImpl(base.href + '/decision', { method: 'POST', redirect: 'error',
          headers: { Authorization: 'Bearer ' + ticket, 'Content-Type': 'application/json' },
          body: '{}', signal });
        const value = await json(response); signal.throwIfAborted();
        if (!response.ok) stop(value.code || 'WEB_UNAVAILABLE');
        return value;
      };
      try {
        const official = new DeepSeekSearchProvider(() => ({ apiKey: ticket, baseURL: base.href,
          model: 'deepseek-v4.1-flash', apiVersion: '2023-06-01', maxTokens: 2048, maxUses: 1,
          recordRequest: value => recordRequest?.(value) }));
        let result;
        try {
          result = await official.search(request, signal);
        } catch {
          // Only the private bridge may supply a failure code. Never expose
          // arbitrary provider error text or retry a signed-in request.
          const { code } = await decision();
          stop(code || 'SEARCH_NO_RESULT');
        }
        // Scope revalidation is required even if the provider parsed a 200.
        const { code } = await decision();
        if (code) stop(code);
        if (!Array.isArray(result?.sources) || result.sources.length === 0) stop('SEARCH_NO_RESULT');
        recordOutcome({ provider: 'deepseek-official' });
        return { ...result, content: '搜索服务：DeepSeek 官方搜索。', sources: result.sources.slice(0, request.maxResults ?? 5),
          truncated: result.truncated || result.sources.length > (request.maxResults ?? 5) };
      } finally { await releaseScope(ticket); }
    } };
}
