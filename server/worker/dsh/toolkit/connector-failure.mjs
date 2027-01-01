// Private worker -> native connector contract. Expose only fixed local
// messages; provider errors can include URLs, input, or authentication data.
const known = new Map([
  ['PLUGIN_NOT_SELECTED', '尚未为当前任务选择该技能。请先查看企业工具目录并选择所需技能。'],
  ['PROJECT_CONFIDENTIAL_WORKSPACE_REQUIRED', '该技能需要保密工作区，请从麦米网页版进入保密工作区后继续。'],
  ['PROJECT_CONFIDENTIAL_OFFLINE', '保密任务全程离线，当前业务操作需要连接公司服务。'],
  ['CONFIDENTIAL_WORKSPACE_REQUIRED', '该技能需要保密工作区，请从麦米网页版进入保密工作区后继续。'],
  ['PROJECT_NOT_SELECTED', '请先选择当前任务所需的项目技能。'],
  ['PLUGIN_NOT_READY', '所选技能当前不可用，请检查企业工具目录中的状态。'],
  ['TOOL_NOT_AVAILABLE', '当前技能未提供这项操作，请查看目录中的可用操作。'],
  ['PROJECT_TOOL_REQUIRED', '该操作需要使用目录中指定的项目工具。'],
  ['PROJECT_CLOUD_REQUIRED', '该项目技能需要在云端工作区中使用。'],
  ['PLUGIN_SELECTION_CHANGED', '当前技能选择已变更，请按最新选择重新发送。'],
  ['TOOL_BUSY', '当前工具仍在处理上一项操作，请等待完成。'],
  ['TOOLKIT_SESSION_REQUIRED', '本次工具请求缺少有效的会话。'],
  ['CLOUD_NATIVE_SCOPE_REQUIRED', '本次工具请求未获当前任务授权。'],
]);
const statuses = new Map([
  [400, '本次工具请求的参数无效。'], [401, '登录授权已失效，请重新进入工作区。'],
  [403, '当前会话没有执行这项工具操作的权限。'], [404, '未找到所请求的工具或操作。'],
  [409, '工具状态已变更，请检查当前任务状态。'], [413, '本次工具请求过大。'],
  [422, '当前工具无法处理所提供的输入。'], [429, '工具请求过多，请稍后重试。'],
  [502, '工具后端未返回有效响应。'], [503, '工具服务暂时不可用，请稍后重试。'],
  [504, '等待工具服务响应超时。'],
]);

const materialTlsGuidance = '本轮未能核验物料结果。请停止重试，待管理员修复证书后再查询。无需更改账号或密钥。不得绕过证书校验、运行命令探测凭据或要求用户提供凭据。';
const ewFailures = new Map([
  ['ew_material_tls_expired', {status:502, detail:'EW 物料服务的 HTTPS 证书已过期。' + materialTlsGuidance}],
  ['ew_material_tls_invalid', {status:502, detail:'EW 物料服务的 HTTPS 证书校验失败。' + materialTlsGuidance}],
  ['ew_login_unverified', {status:403, detail:'EW 未确认当前工号的物料访问身份。首次使用请先在 EW 开通，已开通请联系管理员核对物料接口。'}],
  ['ew_login_expired', {status:401, detail:'无法确认当前登录身份，请重新登录麦米。'}],
  ['ew_result_changed', {status:409, detail:'当前页的查询条件或结果已有变化，请移除续查参数后重新读取这一页。'}],
  ['ew_result_too_large', {status:413, detail:'结果过大，请缩小查询范围。'}],
  ['ew_repo_denied', {status:403, detail:'该知识库当前不在允许检索的公共库范围。'}],
  ['ew_user_key_missing', {status:409, detail:'请在麦米的「EW 个人密钥」中绑定这个平台的 API Key。'}],
  ['ew_user_key_invalid', {status:409, detail:'EW 拒绝了当前绑定的个人 API Key，请检查有效期和平台，再到「EW 个人密钥」更换。'}],
]);

export function gatewayConnectorError(path, response) {
  // Discard the body without reading it. Only accept an exact gateway code on invocation.
  void response.body?.cancel().catch(() => {});
  const error = Object.assign(Error('云端连接器暂时不可用。'), {status:response.status});
  const code = path === '/invoke' ? response.headers.get('X-Maimi-EW-Error') : null;
  if (code && code.length <= 32 && ewFailures.has(code)) error.ewCode = code;
  return error;
}

export function connectorFailure(error) {
  const raw = String(error?.code || error?.message || '').split(':', 1)[0];
  const scopeDenied = raw === 'CLOUD_NATIVE_SCOPE_REQUIRED' || raw === 'cloud task authorization required';
  const status = scopeDenied ? 403 : error?.loginExpired ? 401 : statuses.has(error?.status) ? error.status : 503;
  const ew = ewFailures.get(error?.ewCode);
  if (!scopeDenied && ew?.status === status) return {...ew};
  const detail = scopeDenied ? known.get('CLOUD_NATIVE_SCOPE_REQUIRED') : known.get(raw) || statuses.get(status);
  return {status, detail};
}
