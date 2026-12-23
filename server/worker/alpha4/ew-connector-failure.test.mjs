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
