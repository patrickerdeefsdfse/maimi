import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {test} from 'node:test';
import {pathToFileURL} from 'node:url';

const moduleFile = new URL('../shell/maimi/workspace-read-ahead.mjs', import.meta.url);

test('packaged 0.4 RC.2 startup hints contain only distinct JS or package manifest paths', async () => {
  const text = await fs.readFile(new URL('./workspace-read-ahead.json', moduleFile), 'utf8');
  const files = JSON.parse(text);
  assert.ok(Buffer.byteLength(text) <= 160 * 1024);
  assert.ok(files.length >= 12 && files.length <= 2800);
  assert.equal(new Set(files.map(name => name.toLowerCase())).size, files.length);
  for (const name of files) {
    assert.ok(name.length <= 128);
    assert.match(name, /^(?:@?[\w-][\w.-]*\/)+(?:[\w-][\w.-]*\.[mc]?js|package\.json)$/);
  }
});

async function fixture(t, {duration = 20, cancel = false, stopAfterAsset = false} = {}) {
  const dir = await fs.mkdtemp(path.join(await fs.realpath(tmpdir()), 'maimi-ahead-'));
  t.after(() => fs.rm(dir, {recursive: true, force: true}));
  const pkg = path.join(dir, 'maimi');
  const root = path.join(dir, 'dsh');
  const base = path.join(root, 'node_modules', 'local');
  const controller = new AbortController();
  await fs.mkdir(base, {recursive: true});
  await fs.mkdir(pkg);
  const script = path.join(pkg, 'workspace-read-ahead.mjs');
  await fs.copyFile(moduleFile, script);
  const files = Array.from({length: 16}, (_, i) => 'local/' + i + '.js');
  for (const file of files) await fs.writeFile(path.join(root, 'node_modules', file), 'throw Error("must not execute");');
  const manifest = path.join(pkg, 'workspace-read-ahead.json');
  await fs.writeFile(manifest, JSON.stringify(files));
  const {readAheadWorkspace} = await import(pathToFileURL(script));
  const stats = {peak: 0, reads: 0, opened: 0, closed: 0, assets: [], firstAssetAt: null, assetReads: 0};
  const open = fs.open;
  let now = 0;
  t.mock.method(performance, 'now', () => now);
  t.mock.method(fs, 'open', async (file, mode) => {
    assert.equal(mode, 'r');
    const asset = path.dirname(file) !== base;
    if (asset) stats.firstAssetAt ??= stats.reads;
    if (asset) stats.assets.push(path.relative(path.join(root, 'node_modules', '@deepseek-ai'), file).split(path.sep).join('/'));
    const handle = await open(file, mode);
    stats.opened++;
    stats.peak = Math.max(stats.peak, stats.opened - stats.closed);
    return {
      async read(buffer, offset, count, position) {
        assert.deepEqual([buffer.length, offset, count, position], [4096, 0, 4096, 0]);
        stats.reads++;
        if (asset) stats.assetReads++;
        now += duration;
        if (cancel || (asset && stopAfterAsset)) controller.abort();
        return handle.read(buffer, offset, count, position);
      },
      async close() { await handle.close(); stats.closed++; },
    };
  });
  const run = (location = root) => readAheadWorkspace(location, controller.signal);
  return {run, stats, root, manifest, files, controller};
}

test('a fast sample stops at twelve files without scanning the remainder', async t => {
  const {run, stats} = await fixture(t, {duration: 1});
  await run();
  assert.equal(stats.reads, 12);
  assert.equal(stats.opened, stats.closed);
});

test('a slow sample continues at most three files at a time and closes every handle', async t => {
  const {run, stats, files} = await fixture(t);
  await run();
  assert.equal(stats.reads, files.length);
  assert.deepEqual(stats.assets, []);
  assert.ok(stats.peak > 0 && stats.peak <= 3);
  assert.equal(stats.opened, stats.closed);
});

for (const [name, options] of [['cancellation', {cancel: true}], ['time limit', {duration: 65_001}]]) {
  test(name + ' stops read-ahead and releases files', async t => {
    const {run, stats} = await fixture(t, options);
    await run();
    assert.equal(stats.reads, 1);
    assert.equal(stats.opened, stats.closed);
  });
}

test('unknown runtime, damaged manifest and paths outside packages are ignored', async t => {
  const {run, stats, manifest, root, files, controller} = await fixture(t);
  await run(path.dirname(root));
  for (const value of ['{', JSON.stringify(Array(16).fill('../user.js')), JSON.stringify(Array(2801).fill(files[0]))]) {
    await fs.writeFile(manifest, value);
    await run();
  }
  await fs.rm(manifest);
  await run();
  await fs.writeFile(manifest, JSON.stringify(files));
  controller.abort();
  await run();
  assert.equal(stats.opened, 0);
});

test('read-ahead never follows a redirected dependency directory', async t => {
  const {run, stats, root} = await fixture(t);
  const original = path.join(root, 'node_modules', 'local');
  const other = path.join(root, 'elsewhere');
  await fs.rename(original, other);
  await fs.symlink(other, original, process.platform === 'win32' ? 'junction' : 'dir');
  await run();
  assert.equal(stats.opened, 0);
});

async function withPackages(t, options) {
  const context = await fixture(t, options);
  const scope = path.join(context.root, 'node_modules', '@deepseek-ai');
  for (const file of ['dsh-web-frontend/dist/index.html', 'dsh-web-frontend/dist/assets/index-P1INHkqp.css',
    'dsh-client-ui-react/lib/client.react.js', 'dsh-client-ui-react/package.json', 'dsh-web-frontend/package.json',
    'dsh-test/package.json', 'dsh-test/data.json', 'unrelated folder/package.json']) {
    const target = path.join(scope, file);
    await fs.mkdir(path.dirname(target), {recursive: true});
    await fs.writeFile(target, 'throw Error("do not evaluate or parse");');
  }
  return {...context, scope};
}

test('slow media read scripts first, then only fixed assets, with at most three open files', async t => {
  const {run, files, stats} = await withPackages(t);
  let enumerations = 0;
  const original = fs.readdir;
  t.mock.method(fs, 'readdir', async (...args) => {
    enumerations++;
    return original(...args);
  });
  await run();
  assert.equal(enumerations, 0);
  assert.equal(stats.firstAssetAt, files.length);
  assert.deepEqual(stats.assets.sort(), ['dsh-web-frontend/dist/index.html',
    'dsh-web-frontend/dist/assets/index-P1INHkqp.css', 'dsh-client-ui-react/lib/client.react.js'].sort());
  assert.ok(stats.peak <= 3);
  assert.equal(stats.reads, files.length + 3);
  assert.equal(stats.opened, stats.closed);
});

test('fast media skip all extra reads', async t => {
  const {run, stats} = await withPackages(t, {duration: 1});
  await run();
  assert.deepEqual(stats.assets, []);
  assert.equal(stats.reads, 12);
});

test('asset cancellation releases all lanes', async t => {
  const {run, stats} = await withPackages(t, {stopAfterAsset: true});
  await run();
  assert.ok(stats.assetReads >= 1 && stats.assetReads <= 2);
  assert.ok(stats.assets.length <= 2);
  assert.equal(stats.opened, stats.closed);
});

test('redirected package scopes leave script hints unaffected', async t => {
  const {run, stats, scope, files} = await withPackages(t);
  const other = scope + '-displaced';
  await fs.rename(scope, other);
  await fs.symlink(other, scope, process.platform === 'win32' ? 'junction' : 'dir');
  await run();
  assert.deepEqual(stats.assets, []);
  assert.equal(stats.reads, files.length);
});

test('a first-paint script already hinted by the plugin manifest is opened once', async t => {
  const {run, stats, files, manifest} = await withPackages(t);
  const script = 'dsh-client-ui-react/lib/client.react.js';
  await fs.writeFile(manifest, JSON.stringify([...files, '@deepseek-ai/' + script]));
  await run();
  assert.equal(stats.assets.filter(name => name === script).length, 1);
  assert.equal(stats.reads, files.length + 3);
  assert.equal(stats.opened, stats.closed);
});

test('packaged startup prefers client assets and metadata over already indexed scripts',async t=>{
  const {run,stats,files,root,manifest}=await fixture(t);
  const pkg=path.join(path.dirname(root),'maimi');
  await fs.writeFile(path.join(pkg,'host-assets.bin'),'presence is only a hint');
  const metadata=[];
  for(let i=0;i<12;i++){
    const dir=path.join(root,'node_modules','vendor'+i);
    await fs.mkdir(dir);
    await fs.writeFile(path.join(dir,'package.json'),'{}');
    metadata.push('vendor'+i+'/package.json');
  }
  await fs.writeFile(manifest,JSON.stringify([...files,...metadata]));
  await run();
  assert.equal(stats.opened,12);
  assert.equal(stats.opened,stats.closed);
});
