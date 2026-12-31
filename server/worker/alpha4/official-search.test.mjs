import test from 'node:test';
import assert from 'node:assert/strict';
import { randomBytes, randomUUID } from 'node:crypto';
import { Readable } from 'node:stream';
import { EventEmitter } from 'node:events';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createSearchHost } from '../personal-cloud/search-host.mjs';
import { createOfficialFirstSearch } from '../personal-cloud/official-search-provider.mjs';

const endpoint = 'http://127.0.0.1:3086/__megmeet/search';
const id = () => randomBytes(32).toString('base64url');
const query = 'synthetic search';
const result = (count = 2) => ({ content: [{ type: 'web_search_tool_result',
  content: Array.from({ length: count }, (_, i) => ({ type: 'web_search_result', url: 'https://example.org/' + i })) }] });
const request = { query, maxResults: 1 };

function fixture(t, gateway, afterMessages) {
  const actions = [], calls = [], outcomes = [];
  const task = { lease: 'mcl_' + id() };
  const scope = { generation: 1, sessionId: randomUUID(), rootSessionId: randomUUID() };
  const routeToken = id();
  let finished = 0;
  const host = createSearchHost({
    routeToken, modelBase: 'http://gateway:8080/internal/personal-cloud/model/v1',
    consumeToolTicket: () => ({ scope, task, finish() { finished++; } }),
    resolveScope: () => task, validateTask: () => {},
    fetchImpl: async (url, options) => {
      calls.push(url.pathname);
      assert.equal(options.headers.Authorization, 'Bearer ' + task.lease);
      assert.equal(JSON.parse(options.body).native_session_id, scope.rootSessionId);
      return gateway();
    },
  });
  async function bridge(url, options) {
    assert.ok(url.startsWith(endpoint + '/'));
    const path = new URL(url).pathname;
    actions.push(path.split('/').pop());
    const req = Object.assign(Readable.from([Buffer.from(options.body)]),
      { method: options.method, url: path, headers: Object.fromEntries(new Headers(options.headers)) });
    let response;
    const res = Object.assign(new EventEmitter(), {
      writeHead(status) { this.status = status; },
      end(payload) { response = new Response(payload, { status: this.status }); },
    });
    await host.handle(req, res);
    if (path.endsWith('/messages')) afterMessages?.(host, task);
    return response;
  }
  const post = (action, body, token = routeToken) => bridge(endpoint + '/' + action, {
    method: 'POST', headers: { Authorization: 'Bearer ' + token }, body: JSON.stringify(body),
  });
  const acquireScope = async () => (await (await post('issue', { ticket: 'mtt_' + id() })).json()).ticket;
  const releaseScope = ticket => post('release', { ticket });
  t.mock.method(globalThis, 'fetch', bridge);
  t.after(() => {
    assert.equal(host.busy, false);
    assert.equal(finished, 1);
    assert.deepEqual(calls, ['/internal/personal-cloud/search/messages']);
  });
  const provider = DeepSeekSearchProvider => createOfficialFirstSearch({ DeepSeekSearchProvider, endpoint,
    acquireScope, releaseScope, recordOutcome: value => outcomes.push(value), fetchImpl: bridge });
  return { provider, actions, outcomes, post, acquireScope, releaseScope };
}

function messages() {
  return { model: 'deepseek-v4.1-flash', max_tokens: 2048, tools: [{ type: 'web_search_20250305', name: 'web_search', max_uses: 1 }],
    messages: [{ role: 'user', content: [{ type: 'text', text: 'Perform a web search for the query: ' + query }] }] };
}

// Exercise the installed provider when testing the image. Standalone development
// also covers the previous wire format, with no installed runtime required.
class LegacyProvider {
  constructor(resolve) { this.options = resolve(); }
  async search() {
    const response = await fetch(this.options.baseURL + '/messages', { method: 'POST',
      headers: { Authorization: 'Bearer ' + this.options.apiKey }, body: JSON.stringify(messages()) });
    if (!response.ok) throw Error('untrusted provider error');
    return { sources: (await response.json()).content[0].content };
  }
}
const providers = [LegacyProvider];
if (process.env.MAIMI_TEST_DSH_ROOT) {
  const path = resolve(process.env.MAIMI_TEST_DSH_ROOT, 'node_modules/@deepseek-ai/dsh-web-search-deepseek/lib/index.js');
  providers.push((await import(pathToFileURL(path))).DeepSeekSearchProvider);
}

for (const Provider of providers) {
  test(Provider.name + ' returns only official sources after revalidating the task', async t => {
    const f = fixture(t, () => Response.json(result()));
    const value = await f.provider(Provider).search(request);
    assert.equal(value.sources.length, 1);
    assert.equal(value.sources[0].url, 'https://example.org/0');
    assert.equal(value.truncated, true);
    assert.deepEqual(f.actions, ['issue', 'messages', 'decision', 'release']);
    assert.deepEqual(f.outcomes, [{ provider: 'deepseek-official' }]);
  });
  for (const [status, code] of [[200, 'SEARCH_NO_RESULT'], [401, 'SEARCH_AUTH_REQUIRED'], [429, 'SEARCH_BUSY'],
    [502, 'SEARCH_TIMEOUT'], [502, 'SEARCH_RESPONSE_INVALID'], [503, 'SEARCH_UPSTREAM_UNAVAILABLE'],
    [403, 'SEARCH_MODEL_UNAVAILABLE_FOR_ACCOUNT'], [503, 'SEARCH_UNAVAILABLE'], [502, 'SEARCH_UPSTREAM_UNSUPPORTED']]) {
    test(Provider.name + ' stops after one request for ' + code, async t => {
      const f = fixture(t, () => Response.json(status === 200 ? result(0) : { code }, { status }));
      await assert.rejects(f.provider(Provider).search(request), { code, message: code });
      assert.deepEqual(f.actions, ['issue', 'messages', 'decision', 'release']);
      assert.deepEqual(f.outcomes, []);
    });
  }
  test(Provider.name + ' drops successful results if the task was revoked during parsing', async t => {
    const f = fixture(t, () => Response.json(result()), (host, task) => host.revokeTask(task));
    await assert.rejects(f.provider(Provider).search(request), { code: 'SEARCH_SCOPE_REVOKED' });
    assert.deepEqual(f.actions, ['issue', 'messages', 'decision', 'release']);
    assert.deepEqual(f.outcomes, []);
  });
}

test('an existing ticket cannot invoke another operation or replay the messages request', async t => {
  const f = fixture(t, () => Response.json({ code: 'SEARCH_BUSY' }, { status: 429 }));
  const ticket = await f.acquireScope();
  try {
    assert.equal((await f.post('messages', messages(), ticket)).status, 429);
    assert.deepEqual(await (await f.post('decision', {}, ticket)).json(), { code: 'SEARCH_BUSY' });
    assert.equal((await f.post('fallback', { query, count: 1 }, ticket)).status, 404);
    assert.equal((await f.post('messages', messages(), ticket)).status, 409);
  } finally { await f.releaseScope(ticket); }
});
