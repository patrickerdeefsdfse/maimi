// Only fixed labels and elapsed time cross the diagnostics boundary. No raw
// paths, user names, input, plugin output or absolute timestamps are retained.
const stages = new Map(Object.entries({
  prepare:'准备工作区', host:'启动本机服务', modules:'加载模块', profile:'读取配置',
  plugins:'加载插件', services:'初始化服务', desktop:'连接桌面',
}));
const failures = new Map(Object.entries({
  access:'目录或文件访问受限', space:'存储空间不足', unavailable:'运行文件缺失',
  busy:'资源正在使用', runtime:'运行环境不匹配', memory:'可用内存不足',
  timeout:'等待超时', cancelled:'已取消', local:'本机连接异常',
  exit:'本机服务提前结束', unknown:'启动未完成',
}));
const reasons = new Map(Object.entries({
  EACCES:'access', EPERM:'access', EROFS:'access', ENOSPC:'space', EDQUOT:'space',
  ENOENT:'unavailable', MODULE_NOT_FOUND:'unavailable', ERR_MODULE_NOT_FOUND:'unavailable',
  EBUSY:'busy', EADDRINUSE:'busy', ENOMEM:'memory', ERR_WORKER_OUT_OF_MEMORY:'memory',
  NATIVE_RUNTIME_VERSION_MISMATCH:'runtime', ERR_DLOPEN_FAILED:'runtime',
  DESKTOP_LOCAL_ENTRY_UNAVAILABLE:'local', NATIVE_READY_URL_INVALID:'local',
  'workspace-timeout':'timeout', DESKTOP_START_CANCELLED:'cancelled', NATIVE_HOST_EXITED:'exit',
}));
export function startupFailure(error) {
  try {
    return reasons.get(error?.code) ?? reasons.get(error?.cause?.code) ??
      reasons.get(error?.message) ?? (error?.name==='AbortError' ? 'cancelled' : 'unknown');
  } catch { return 'unknown'; }
}

let latest;
// A child may exit before the stderr pipe delivers its final chunk. A failed
// spawn can also emit close without exit. Release shutdown immediately in both
// cases and wait only on failed starts for the diagnostic stream to drain.
export function watchHostTermination(child, onExit, graceMs=250) {
  const ended=Promise.withResolvers();
  const closed=Promise.withResolvers();
  let done=false;
  function exit() {
    if (done) return;
    done=true;
    ended.resolve();
    onExit();
  }
  child.once('exit',exit);
  child.once('close',()=>{
    child.off('exit',exit);
    closed.resolve();
    exit();
  });
  return {
    stopped:ended.promise,
    async drain(){
      let timer;
      try {
        await Promise.race([closed.promise,new Promise(resolve=>{timer=setTimeout(resolve,graceMs);})]);
      } finally { clearTimeout(timer); }
    },
  };
}

export function beginWorkspaceStartup(now = () => performance.now()) {
  const start = now();
  let stage='prepare', result, stderrHint;
  const elapsed = () => Math.max(0, Math.round((now()-start)/1000));
  const label = () => stages.get(stage)+' · '+elapsed()+' 秒';
  latest = () => result ?? '工作区启动中 · '+label();
  return {
    stage(next) {
      if (!result && stages.has(next)) stage=next;
    },
    stderr(chunk) {
      // An import failure can occur before the child installs its IPC handler.
      // Keep only one enum, never the output itself. It is an advisory hint.
      if (result || !Buffer.isBuffer(chunk)) return;
      const match = /\b(?:EACCES|EPERM|EROFS|ENOSPC|EDQUOT|ENOENT|MODULE_NOT_FOUND|ERR_MODULE_NOT_FOUND|EBUSY|EADDRINUSE|ENOMEM|ERR_WORKER_OUT_OF_MEMORY|ERR_DLOPEN_FAILED)\b/.exec(chunk.subarray(0,4096).toString('latin1'));
      if (match) stderrHint=reasons.get(match[0]);
    },
    fail(reason) {
      if (result) return;
      const hint = stderrHint && (reason==='unknown' || reason==='exit') ? ' · 可能与'+failures.get(stderrHint)+'有关' : '';
      result='工作区启动 · '+label()+' · '+(failures.get(reason) ?? failures.get('unknown'))+hint;
    },
    ready() { result ??= '工作区已就绪 · 启动耗时 '+elapsed()+' 秒'; },
  };
}
export function workspaceStartupSummary() { return latest?.() ?? ''; }
