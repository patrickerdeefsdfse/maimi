import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import fs from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {test} from 'node:test';
import {desktopPilotInventory,stageDesktopPilot,verifyDesktopPilot} from '../scripts/verify-windows-security.mjs';

const managed = 'plugins/managed/runtime';
const engine = 'bin/maimi-pilot-engine.exe';
const sha = data => createHash('sha256').update(data).digest('hex');

function fixture(t) {
  const dir = fs.mkdtempDisposableSync(path.join(tmpdir(), 'maimi-pilot-pack-'));
  t.after(() => dir.remove());
  const repo = path.join(dir.path,'desktop');
  const app = path.join(dir.path,'独立 装配','resources/app');
  const host = 'maimi/managed-plugin-source';
  const source = path.join(repo,'shell',host,'desktop-pilot');
  const runtime = path.join(repo,'runtime',managed,'desktop-pilot');
  const stage = path.join(app,'dsh',managed,'desktop-pilot');
  const pkg = {name:'maimi-desktop-pilot',version:'1.1.0',main:'index.mjs',
    maimi:{surface:'desktop',platform:'win32',grantSkillKey:'maimi-desktop-pilot',engineSha256:sha('inert bytes'),
      consentPolicy:'local-task-v2',grantSha256:sha('grant fixture')}};
  const data = {'SKILL.md':'about', [engine]:'inert bytes', 'core/pilot-core.mjs':'core',
    'index.mjs':'throw Error("Do not run")','package.json':JSON.stringify(pkg)};
  function write(root, file, body) {
    const target = path.join(root,file);
    fs.mkdirSync(path.dirname(target),{recursive:true});
    fs.writeFileSync(target,body);
  }
  for (const root of [source,runtime])
    for (const [file,body] of Object.entries(data)) write(root,file,body);
  for (const root of [path.join(repo,'shell',host),path.join(app,host)]) {
    write(root,'profile.mjs','host profile');
    write(root,'policy.mjs','host policy');
    for (const file of ['distributed-sync.mjs','distributed-runtime.mjs','company-desktop-session.mjs','native-company-host.mjs'])
      write(path.dirname(root),file,'host '+file);
  }
  for (const root of [runtime,stage]) write(path.dirname(root),'policy.mjs','runtime policy');
  write(path.dirname(stage),'browser/index.mjs','existing');
  const files = [...Object.entries(data).map(([file,body]) => ['desktop-pilot/'+file,body]), ['policy.mjs','runtime policy']]
    .map(([file,body]) => ({path:managed+'/'+file,bytes:Buffer.byteLength(body),sha256:sha(body),executable:false}));
  const seal = (rows = files) => write(app,'dsh/desktop-runtime.json',JSON.stringify({
    schemaVersion:1, platform:'win32', arch:'x64', files:rows,
  }));
  return {repo,app,source,runtime,stage,host:path.join(app,host),pkg,files,write,seal,
    copy:() => stageDesktopPilot(app,repo),check:() => verifyDesktopPilot(app,repo)};
}

test('Windows stages five Pilot files once, alongside the old plugins, and checks the seal', t => {
  const {repo,stage,host,files,seal,copy,check} = fixture(t);
  const inventory = desktopPilotInventory(repo);
  assert.deepEqual(inventory.files.map(file => file.path),['SKILL.md',engine,'core/pilot-core.mjs','index.mjs','package.json']);
  copy();
  copy();
  assert.equal(fs.existsSync(path.join(host,'desktop-pilot')),false);
  assert.equal(fs.readFileSync(path.join(stage,'../browser/index.mjs'),'utf8'),'existing');
  assert.equal(fs.readFileSync(path.join(stage,engine),'utf8'),'inert bytes');
  seal([{path:'node_modules/example/package.json'}, ...files]);
  check();
});

test('Pilot rejects the previous consent policy even with the same plugin version and grant', t => {
  const {source,runtime,stage,pkg,write,copy} = fixture(t);
  const stale = {...pkg,maimi:{...pkg.maimi,consentPolicy:'local-each-v1'}};
  write(runtime,'package.json',JSON.stringify(stale));
  assert.throws(copy,/runtime differs/);
  write(source,'package.json',JSON.stringify(stale));
  assert.throws(copy,/Invalid Windows Desktop Pilot package/);
  assert.equal(fs.existsSync(stage),false);
});

test('Pilot refuses mismatched inputs and a changed binary copied into both trees', t => {
  const {source,runtime,stage,write,copy} = fixture(t);
  write(runtime,engine,'changed');
  assert.throws(copy,/runtime differs/);
  write(source,engine,'changed');
  assert.throws(copy,/Unrecognized Desktop Pilot engine/);
  assert.equal(fs.existsSync(stage),false);
});

test('Pilot refuses the wrong target, version or grant and missing or additional files', t => {
  const {source,runtime,pkg,write,copy} = fixture(t);
  for (const invalid of [{...pkg,version:'1.0.0'},...['platform','surface','grantSkillKey','grantSha256','consentPolicy'].map(key =>
    ({...pkg,maimi:{...pkg.maimi,[key]:'web'}}))]) {
    for (const root of [source,runtime]) write(root,'package.json',JSON.stringify(invalid));
    assert.throws(copy,/Invalid Windows Desktop Pilot package/);
  }
  for (const root of [source,runtime]) write(root,'package.json',JSON.stringify(pkg));
  write(runtime,'core/debug.log','extra');
  assert.throws(copy,/Unexpected Desktop Pilot core/);
  fs.unlinkSync(path.join(source,engine));
  assert.throws(copy,/Unexpected Desktop Pilot binary/);
});

test('Pilot refuses stale host or runtime policy and duplicate source directories', t => {
  const {stage,host,write,copy} = fixture(t);
  write(host,'profile.mjs','old');
  assert.throws(copy,/Stale host profile/);
  write(host,'profile.mjs','host profile');
  write(path.dirname(host),'distributed-sync.mjs','old');
  assert.throws(copy,/Stale host distributed-sync/);
  write(path.dirname(host),'distributed-sync.mjs','host distributed-sync.mjs');
  write(path.dirname(stage),'policy.mjs','host policy');
  assert.throws(copy,/Stale runtime policy/);
  write(path.dirname(stage),'policy.mjs','runtime policy');
  write(path.dirname(host),'old/bin/MAIMI-PILOT-ENGINE.EXE','legacy');
  assert.throws(copy,/Duplicate Desktop Pilot/);
  fs.unlinkSync(path.join(path.dirname(host),'old/bin/MAIMI-PILOT-ENGINE.EXE'));
  write(host,'desktop-pilot/index.mjs','old');
  assert.throws(copy,/Duplicate Desktop Pilot/);
});

test('Pilot does not follow a linked staging folder or overwrite a partial copy', t => {
  const {stage,source,write,copy} = fixture(t);
  fs.symlinkSync(source,stage,process.platform === 'win32' ? 'junction' : 'dir');
  assert.throws(copy,/Expected real Windows build directory/);
  fs.unlinkSync(stage);
  write(stage,'index.mjs','old');
  assert.throws(copy,/Unexpected Desktop Pilot files/);
  assert.equal(fs.readFileSync(path.join(stage,'index.mjs'),'utf8'),'old');
});

test('Pilot requires the exact runtime entries and rechecks installed bytes before packaging', t => {
  const {files,stage,write,copy,seal,check} = fixture(t);
  copy();
  for (const rows of [files.slice(1), [...files,files[0]], [...files.slice(0,-1),{...files.at(-1),sha256:sha('changed')}],
    [{...files[0],bytes:123},...files.slice(1)]]) {
    seal(rows);
    assert.throws(check,/runtime seal mismatch/);
  }
  seal();
  check();
  write(stage,engine,'changed');
  assert.throws(check,/Staged Desktop Pilot differs/);
});
