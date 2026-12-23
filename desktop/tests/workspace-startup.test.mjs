import assert from 'node:assert/strict';
import {test} from 'node:test';
import {EventEmitter} from 'node:events';
import {beginWorkspaceStartup,startupFailure,workspaceStartupSummary,watchHostTermination} from '../shell/maimi/workspace-startup.mjs';

test('workspace diagnostics keep fixed labels and freeze elapsed time after failure',()=>{
  assert.equal(workspaceStartupSummary(),'');
  let t=0;
  const boot=beginWorkspaceStartup(()=>t);
  boot.stage('plugins');
  boot.stage('unexpected account data');
  t=7100;
  boot.stderr(Buffer.from('example user\\Documents\\sensitive.txt EACCES: private content'));
  assert.equal(workspaceStartupSummary(),'工作区启动中 · 加载插件 · 7 秒');
  boot.fail('exit');
  t=99000;
  boot.ready();
  assert.equal(workspaceStartupSummary(),'工作区启动 · 加载插件 · 7 秒 · 本机服务提前结束 · 可能与目录或文件访问受限有关');
});

test('structured workspace errors take priority over stderr, unsupported text stays private',()=>{
  const boot=beginWorkspaceStartup(()=>1);
  boot.stage('profile');
  boot.stderr(Buffer.from('example EACCES'));
  boot.fail(startupFailure({cause:{code:'ENOSPC'},message:'C:\\private\\user'}));
  assert.equal(workspaceStartupSummary(),'工作区启动 · 读取配置 · 0 秒 · 存储空间不足');
  const next=beginWorkspaceStartup(()=>1);
  next.stderr(Buffer.from('private user'));
  next.fail('private data via IPC');
  assert.equal(workspaceStartupSummary(),'工作区启动 · 准备工作区 · 0 秒 · 启动未完成');
});

test('stale startup events cannot overwrite another session or report spurious failures',()=>{
  let t=0;
  const stale=beginWorkspaceStartup(()=>t);
  const next=beginWorkspaceStartup(()=>t);
  t=4100;
  next.ready();
  t=9100;
  next.fail('unavailable');
  stale.fail('timeout');
  assert.equal(workspaceStartupSummary(),'工作区已就绪 · 启动耗时 4 秒');
});

test('only recognized low-level causes are reported, with no raw exception strings',()=>{
  for(const [error,expected] of [
    [{code:'ERR_MODULE_NOT_FOUND'},'unavailable'],[{code:'EPERM'},'access'],
    [Error('NATIVE_RUNTIME_VERSION_MISMATCH'),'runtime'],[Error('workspace-timeout'),'timeout'],
    [Error('NATIVE_HOST_EXITED'),'exit'],[Error('DESKTOP_START_CANCELLED'),'cancelled'],
    [Object.assign(Error('details'),{name:'AbortError'}),'cancelled'],
    [Error('private file name EPERM'),'unknown'],[{get code(){throw Error('secret');}},'unknown']
  ])assert.equal(startupFailure(error),expected);
});
test('startup retains a final stderr hint between exit and close and never leaks the text',async()=>{
  const boot=beginWorkspaceStartup(()=>0),child=new EventEmitter();
  let exits=0;
  const lifecycle=watchHostTermination(child,()=>{exits++;});
  child.emit('exit',1);
  await lifecycle.stopped;
  const drained=lifecycle.drain();
  boot.stderr(Buffer.from('late user data ENOSPC example'));
  child.emit('close',1);
  await drained;
  boot.fail('exit');
  assert.equal(exits,1);
  assert.match(workspaceStartupSummary(),/本机服务提前结束 · 可能与存储空间不足有关$/);
  assert.doesNotMatch(workspaceStartupSummary(),/late|user|ENOSPC|example/);
});

test('a spawn failure can close without exit and settle every waiter',async()=>{
  const child=new EventEmitter();
  let exits=0;
  const lifecycle=watchHostTermination(child,()=>{exits++;});
  child.emit('close',-1);
  await lifecycle.stopped;
  await lifecycle.drain();
  assert.equal(exits,1);
  assert.equal(child.listenerCount('exit'),0);
});

test('an inherited pipe cannot stall a retry indefinitely',async()=>{
  const child=new EventEmitter();
  const lifecycle=watchHostTermination(child,()=>{},5);
  child.emit('exit',1);
  await lifecycle.stopped;
  await lifecycle.drain();
  child.emit('close',1);
});
