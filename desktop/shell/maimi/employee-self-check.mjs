import {open, unlink} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {join} from 'node:path';
import deployment from './company-auth/deployment.cjs';
import companyAuth from './company-auth/auth.cjs';

async function canWrite(workspace) {
  const probe = join(workspace, '.maimi-self-check-' + randomUUID());
  const handle = await open(probe, 'wx', 0o600);
  try { await handle.writeFile('1'); }
  finally {
    try { await handle.close(); } finally { await unlink(probe); }
  }
}

/** Called by the native application menu; all network destinations and result text are fixed. */
export async function desktopSelfCheck({
  token, workspace, gateway = deployment.GATEWAY, request = companyAuth.gatewayFetch,
} = {}) {
  async function remote(key, label) {
    let trace = '';
    const isGateway = key === 'gateway';
    if (!isGateway && !token) return label + ' · 待确认　请先完成公司登录。';
    try {
      const url = gateway + (isGateway ? '/maimi/download?view=check' : '/v1/personal-cloud/self-check/' + key);
      const res = await request(url, {method:isGateway?'HEAD':'GET', redirect:'error',
        headers:isGateway?{}:{Authorization:'Bearer ' + token}, signal:AbortSignal.timeout(8000)});
      const id = res.headers.get('X-Maimi-Trace-Id') || '';
      if (/^[a-f0-9]{32}$/.test(id)) trace = '　诊断码 ' + id;
      if (res.status === 401) return label + ' · 待确认　请重新登录。' + trace;
      if (!res.ok || (isGateway && res.headers.get('X-Maimi-Service') !== 'gateway')) throw Error();
      if (!isGateway) {
        const result = await res.json();
        if (result.check !== key) throw Error();
        if (key === 'models' && result.status === 'empty') return label + ' · 待确认　请联系管理员核对模型授权。';
        if (result.status !== 'ready') throw Error();
      }
      return label + ' · 正常';
    } catch {
      return label + ' · 异常　' + (isGateway ? '请检查公司网络连接。' : '请重新登录或稍后重试。') + trace;
    }
  }
  // Explicitly requested, read-only diagnostic. A successful download page
  // alone is insufficient to report availability of the login service.
  async function loginEndpoint() {
    let status = '';
    try {
      const res = await request(gateway + '/v1/desktop/auth/session?capabilities=remembered-login-v1', {
        method:'GET', signal:AbortSignal.timeout(8000), headers:{}, redirect:'error', credentials:'omit', cache:'no-store',
      });
      const trace = res.headers.get('X-Maimi-Trace-Id') || '';
      status = '　HTTP ' + res.status + (/^[a-f0-9]{32}$/.test(trace) ? '　诊断码 ' + trace : '');
      if (!res.ok || !/^application\/json\b/i.test(res.headers.get('content-type') || '')) {
        void res.body?.cancel().catch(() => {});
        return '登录接口 · 未确认' + status;
      }
      const value = await res.json();
      if (value?.protocol === 1 && typeof value.remembered_login === 'boolean') {
        return '登录接口 · 可连接　尚未验证账号授权或完成登录。';
      }
    } catch { /* Never display raw network errors or response bodies. */ }
    return '登录接口 · 未确认　请将自检摘要交给 IT。' + status;
  }
  async function localCheck() {
    if (!workspace) return '本机工作目录 · 待确认　进入桌面工作区后可检查。';
    try {
      await canWrite(workspace);
      return '本机工作目录 · 正常　已验证可创建、写入和删除临时文件。';
    } catch {
      return '本机工作目录 · 异常　请核对当前账号的工作区写入权限。';
    }
  }
  const [gatewayStatus, sessionStatus, modelStatus, local, login] = await Promise.all([
    remote('gateway','公司网关'), remote('session','IAM 登录'), remote('models','模型目录'), localCheck(), token ? '' : loginEndpoint(),
  ]);
  return ['麦米环境自检（桌面）',new Date().toISOString(),gatewayStatus,login,sessionStatus,modelStatus,local].filter(Boolean).join('\n');
}
