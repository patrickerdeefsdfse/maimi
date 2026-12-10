import {open, unlink} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {join} from 'node:path';
import deployment from './company-auth/deployment.cjs';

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
  token, workspace, hasWps, gateway = deployment.GATEWAY, request = fetch,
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
  async function localChecks() {
    if (!workspace || !hasWps) return ['本机工作目录 · 待确认　进入桌面工作区后可检查。','WPS 读取技能 · 待确认　进入桌面工作区后可检查。'];
    const [write, skill] = await Promise.allSettled([canWrite(workspace), hasWps()]);
    return [
      write.status === 'fulfilled' ? '本机工作目录 · 正常　已验证可创建、写入和删除临时文件。' : '本机工作目录 · 异常　请核对当前账号的工作区写入权限。',
      skill.status === 'fulfilled' && skill.value === true ? 'WPS 读取技能 · 正常　当前工作区已发现 wps-read。' : 'WPS 读取技能 · 待确认　请检查桌面版本并重开工作区。',
    ];
  }
  const [gatewayStatus, sessionStatus, modelStatus, local] = await Promise.all([
    remote('gateway','公司网关'), remote('session','IAM 登录'), remote('models','模型目录'), localChecks(),
  ]);
  return ['麦米环境自检（桌面）',new Date().toISOString(),gatewayStatus,sessionStatus,modelStatus,...local].join('\n');
}
