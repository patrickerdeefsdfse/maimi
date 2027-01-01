import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import test from 'node:test';
import { connectorFailure, gatewayConnectorError } from '../dsh/toolkit/connector-failure.mjs';
import { createToolkit } from '../dsh/toolkit/session-tools.mjs';

function rejected(status, code, path = '/invoke') {
  const headers = new Headers();
  if (code) headers.set('x-maimi-ew-error', code);
  return gatewayConnectorError(path, Response.json({detail:'untrusted diagnostic'}, {status, headers}));
}

test('EW invocation failures survive tool selection and use fixed local messages', async t => {
  const connector = 'technical-research', action = 'search_kb';
  const session_id = randomUUID(), context = {clientKey:'fixture', modelTaskAuthorized:true};
  let failure;
  const toolkit = createToolkit({remote:async path => {
    if (path === '/catalog') return {items:[{plugin_key:connector, status:'ready', tools:[{name:action}]}]};
    assert.equal(path, '/invoke');
    throw failure;
  }});
  t.after(() => toolkit.close());
  await toolkit.execute({operation:'select', session_id, plugins:[connector]}, context);
  for (const [code, status, expected] of [
    ['ew_login_unverified', 403, /首次使用请先在 EW 开通/],
    ['ew_login_expired', 401, /无法确认当前登录身份，请重新登录麦米/],
    ['ew_result_changed', 409, /移除续查参数后重新读取这一页/],
    ['ew_result_too_large', 413, /结果过大，请缩小查询范围/],
    ['ew_repo_denied', 403, /不在允许检索的公共库范围/],
    ['ew_user_key_missing', 409, /绑定这个平台/],
    ['ew_user_key_invalid', 409, /检查有效期/],
  ]) {
    failure = rejected(status, code);
    await assert.rejects(toolkit.execute({operation:'invoke', session_id, connector, action, arguments:{}}, context), error => {
      const result = connectorFailure(error);
      assert.equal(result.status, status);
      assert.match(result.detail, expected);
      assert.doesNotMatch(result.detail, /untrusted/);
      return true;
    });
  }
});

test('unknown, duplicate, missing and mismatched codes keep the original status guidance', () => {
  for (const code of [null, 'unknown', 'ew_result_changed:extra', 'ew_result_changed, ew_result_changed',
                      'EW_RESULT_CHANGED', 'x'.repeat(4096), 'ew_result_too_large']) {
    assert.deepEqual(connectorFailure(rejected(409, code)), connectorFailure({status:409}));
  }
  for (const path of ['/catalog', '/confirm', '/stop']) {
    assert.deepEqual(connectorFailure(rejected(409, 'ew_result_changed', path)), connectorFailure({status:409}));
  }
  assert.equal(connectorFailure(rejected(413)).detail, '本次工具请求过大。');
  assert.deepEqual(connectorFailure(rejected(401, 'ew_repo_denied')), connectorFailure({status:401}));
  const expired = Object.assign(rejected(409, 'ew_result_changed'), {loginExpired:true});
  assert.deepEqual(connectorFailure(expired), connectorFailure({status:401}));
  const denied = Object.assign(rejected(403, 'ew_repo_denied'), {code:'CLOUD_NATIVE_SCOPE_REQUIRED'});
  assert.deepEqual(connectorFailure(denied), connectorFailure({code:denied.code}));
});

test('the gateway error stream is cancelled before any body read', () => {
  let cancelled = false, reads = 0;
  const body = new ReadableStream({
    pull() { reads++; },
    cancel() { cancelled = true; },
  }, {highWaterMark:0});
  const error = gatewayConnectorError('/invoke', new Response(body, {status:409}));
  assert.equal(cancelled, true);
  assert.equal(reads, 0);
  assert.deepEqual(connectorFailure(error), connectorFailure({status:409}));
});

test('EW material certificate failures stop the current query with no retry or credential request', async t => {
  const connector = 'material-selection';
  const requests = [
    ['categories', {}],
    ['search_materials', {q:'fixture'}],
    ['search_replacements', {item_code:'fixture'}],
    ['search_datasheets', {q:'fixture'}],
  ];
  const tools = requests.map(([name]) => ({name}));
  const session_id = randomUUID(), context = {clientKey:'fixture', modelTaskAuthorized:true};
  let code, calls = 0;
  const toolkit = createToolkit({remote:async path => {
    if (path === '/catalog') return {items:[{plugin_key:connector, status:'ready', tools}]};
    assert.equal(path, '/invoke');
    calls++;
    throw rejected(502, code);
  }});
  t.after(() => toolkit.close());
  await toolkit.execute({operation:'select', session_id, plugins:[connector]}, context);
  for (const [failure, reason] of [
    ['ew_material_tls_expired', '证书已过期'],
    ['ew_material_tls_invalid', '证书校验失败'],
  ]) {
    code = failure;
    for (const [action, args] of requests) {
      const before = calls;
      const task = {operation:'invoke', session_id, connector, action, arguments:args};
      await assert.rejects(toolkit.execute(task, context), error => {
        const {status, detail} = connectorFailure(error);
        assert.equal(status, 502);
        assert.ok(detail.includes(reason));
        assert.match(detail, /本轮未能核验物料结果。请停止重试/);
        assert.match(detail, /无需更改账号或密钥/);
        assert.match(detail, /不得绕过证书校验、运行命令探测凭据或要求用户提供凭据/);
        assert.doesNotMatch(detail, /untrusted|fixture|https?:\/\//i);
        return true;
      });
      assert.equal(calls, before + 1);
    }
  }
});

test('only exact 502 invoke headers qualify for EW material certificate guidance', () => {
  const fallback = {status:502, detail:'工具后端未返回有效响应。'};
  for (const code of ['ew_material_tls_expired', 'ew_material_tls_invalid']) {
    for (const path of ['/catalog', '/stop', '/confirm']) {
      assert.deepEqual(connectorFailure(rejected(502, code, path)), fallback);
    }
    for (const bad of [null, code.toUpperCase(), code + ':extra', code + ', ' + code]) {
      assert.deepEqual(connectorFailure(rejected(502, bad)), fallback);
    }
    for (const status of [401, 403, 409, 503, 504]) {
      assert.deepEqual(connectorFailure(rejected(status, code)), connectorFailure({status}));
    }
    const denied = Object.assign(rejected(502, code), {code:'CLOUD_NATIVE_SCOPE_REQUIRED'});
    assert.deepEqual(connectorFailure(denied), connectorFailure({code:denied.code}));
    const expired = Object.assign(rejected(502, code), {loginExpired:true});
    assert.deepEqual(connectorFailure(expired), connectorFailure({status:401}));
    assert.deepEqual(connectorFailure({status:502, message:code}), fallback);
  }
});
