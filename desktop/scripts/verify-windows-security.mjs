import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

const desktop = path.resolve(import.meta.dirname, '..');
const hostPolicy = 'maimi/managed-plugin-source';
const managed = 'plugins/managed/runtime';
const pilot = 'desktop-pilot';
const engine = 'bin/maimi-pilot-engine.exe';
const pilotFiles = ['SKILL.md', engine, 'core/pilot-core.mjs', 'index.mjs', 'package.json'];
const hostFiles = ['distributed-sync.mjs','distributed-runtime.mjs','company-desktop-session.mjs','native-company-host.mjs'];

function directory(root, relative) {
  let current = root;
  for (const part of ['', ...relative.split('/')]) {
    current = path.join(current, part);
    if (!fs.lstatSync(current).isDirectory()) throw Error('Expected real Windows build directory: '+current);
  }
  return current;
}

function fingerprint(root, file) {
  const entry = path.join(root, file);
  const stat = fs.lstatSync(entry);
  if (!stat.isFile() || !stat.size) throw Error('Invalid Desktop Pilot input: '+entry);
  return {path:file, bytes:stat.size, sha256:createHash('sha256').update(fs.readFileSync(entry)).digest('hex')};
}

// The source and runtime copies are build inputs. Only these five files ship.
function inventory(root) {
  const folder = directory(root, pilot);
  assert.deepEqual(fs.readdirSync(folder).sort(), ['SKILL.md','bin','core','index.mjs','package.json'], 'Unexpected Desktop Pilot files');
  assert.deepEqual(fs.readdirSync(directory(folder,'bin')), ['maimi-pilot-engine.exe'], 'Unexpected Desktop Pilot binary');
  assert.deepEqual(fs.readdirSync(directory(folder,'core')), ['pilot-core.mjs'], 'Unexpected Desktop Pilot core');
  return pilotFiles.map(file => fingerprint(folder, file));
}

/** Rebuild a deterministic inventory from the two reviewed desktop trees without importing the plugin. */
export function desktopPilotInventory(repo = desktop) {
  const source = directory(repo, 'shell/'+hostPolicy);
  const files = inventory(source);
  const pkg = JSON.parse(fs.readFileSync(path.join(source,pilot,'package.json'),'utf8'));
  if (pkg.name !== 'maimi-desktop-pilot' || pkg.version !== '1.1.0' || pkg.main !== 'index.mjs'
    || pkg.maimi?.surface !== 'desktop' || pkg.maimi.platform !== 'win32' || pkg.maimi.grantSkillKey !== pkg.name
    || pkg.maimi.consentPolicy !== 'local-task-v2' || typeof pkg.maimi.grantSha256 !== 'string'
    || !/^[a-f0-9]{64}$/u.test(pkg.maimi.grantSha256))
    throw Error('Invalid Windows Desktop Pilot package');
  if (typeof pkg.maimi.engineSha256 !== 'string' || files.find(f => f.path === engine).sha256 !== pkg.maimi.engineSha256.toLowerCase())
    throw Error('Unrecognized Desktop Pilot engine');
  assert.deepEqual(inventory(directory(repo,'runtime/'+managed)), files, 'Desktop Pilot runtime differs from source');
  return {name:pkg.name, version:pkg.version, files};
}

function checkPilotLayout(app, repo) {
  const host = directory(app, hostPolicy);
  const hostRoot = path.join(app,'maimi');
  const sourceRoot = directory(repo,'shell/maimi');
  for (const {name} of fs.readdirSync(hostRoot,{recursive:true,withFileTypes:true})) {
    if (name.toLowerCase() === pilot || name.toLowerCase() === path.basename(engine))
      throw Error('Duplicate Desktop Pilot under maimi');
  }
  for (const file of ['profile.mjs','policy.mjs'])
    assert.deepEqual(fingerprint(host,file), fingerprint(directory(repo,'shell/'+hostPolicy),file), 'Stale host '+file);
  // Incremental builds may inherit an older grant handler from the prior package.
  for (const file of hostFiles)
    assert.deepEqual(fingerprint(hostRoot,file), fingerprint(sourceRoot,file), 'Stale host '+file);
  const runtime = directory(app,'dsh/'+managed);
  assert.deepEqual(fingerprint(runtime,'policy.mjs'), fingerprint(directory(repo,'runtime/'+managed),'policy.mjs'), 'Stale runtime policy.mjs');
  return runtime;
}

/** Install before sealing. A previous or partial copy must never be silently overwritten. */
export function stageDesktopPilot(app, repo = desktop) {
  const {files} = desktopPilotInventory(repo);
  const runtime = checkPilotLayout(app, repo);
  const target = path.join(runtime,pilot);
  if (!fs.lstatSync(target,{throwIfNoEntry:false})) {
    fs.mkdirSync(target);
    for (const sub of ['bin','core']) fs.mkdirSync(path.join(target,sub));
    for (const file of pilotFiles)
      fs.copyFileSync(path.join(repo,'runtime',managed,pilot,file),path.join(target,file),fs.constants.COPYFILE_EXCL);
  }
  assert.deepEqual(inventory(runtime), files, 'Staged Desktop Pilot differs from source');
}

/** Recheck the installed bytes and the DSH runtime seal before compression. */
export function verifyDesktopPilot(app, repo = desktop) {
  const {files} = desktopPilotInventory(repo);
  const runtime = checkPilotLayout(app,repo);
  assert.deepEqual(inventory(runtime), files, 'Staged Desktop Pilot differs from source');
  const seal = JSON.parse(fs.readFileSync(path.join(app,'dsh','desktop-runtime.json'),'utf8'));
  if (seal.schemaVersion !== 1 || seal.platform !== 'win32' || seal.arch !== 'x64')
    throw Error('Expected a sealed Windows x64 runtime');
  const prefix = managed+'/'+pilot+'/';
  const policy = managed+'/policy.mjs';
  const sealed = seal.files.filter(({path}) => path.toLowerCase().startsWith(prefix) || path.toLowerCase() === policy);
  const expected = [...files.map(f => ({...f,path:prefix+f.path})), {...fingerprint(runtime,'policy.mjs'),path:policy}];
  assert.deepEqual(sealed, expected.map(f => ({...f,executable:false})), 'Desktop Pilot runtime seal mismatch');
}

if (import.meta.main && process.argv[2] === '--desktop-pilot')
  console.log(JSON.stringify(desktopPilotInventory(), null, 2));

/** Verify component pins before packaging a prepared Windows application. */
export async function verifyWindowsSecurity(packed,pins) {
  const security=pins.windowsSecurityComponents;
  if (!security) return;
  const json=name=>JSON.parse(fs.readFileSync(path.join(packed,name),'utf8'));
  const sha=async name=>{
    const hash=createHash('sha256');
    for await(const block of fs.createReadStream(path.join(packed,name))) hash.update(block);
    return hash.digest('hex');
  };
  assert.equal(fs.readFileSync(path.join(packed,'version'),'utf8').trim(),pins.electron,'Windows Electron');
  const runtime='resources/runtime/primary-runtime';
  const primary=json(runtime+'/runtime.json');
  assert.equal(primary.node,security.nodeWindowsX64.version,'offline work-space Node');
  assert.equal(await sha(runtime+'/dependencies/node/bin/node.exe'),security.nodeWindowsX64.exeSha256,'bundled Node executable');
  assert.equal(primary.pythonPackages.Pillow,security.pillowWindowsCP312.version,'offline Pillow');
  assert.equal(primary.payloadDigest,security.primaryRuntimeDigest,'office tools cache identity');
  const modules='resources/app/dsh/node_modules/';
  for(const [name,entry] of Object.entries(security.npmOverrides)){
    assert.equal(json(modules+name+'/package.json').version,entry.version,name);
  }
  for(const [relative,version] of Object.entries(security.undiciByInstallPath)){
    assert.equal(json(relative+'/package.json').version,version,relative);
  }
  for(const [relative,expected] of Object.entries(security.bundledBrowserAssets)){
    assert.equal(await sha(relative),expected,relative);
  }
}
