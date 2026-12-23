import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {test} from 'node:test';
import {pathToFileURL} from 'node:url';

const moduleFile = new URL('../shell/maimi/workspace-read-ahead.mjs', import.meta.url);

test('the packaged RC.4 read list contains only distinct relative JS paths', async () => {
  const text = await fs.readFile(new URL('./workspace-read-ahead.json', moduleFile), 'utf8');
  const files = JSON.parse(text);
  assert.ok(Buffer.byteLength(text) <= 96 * 1024);
  assert.ok(files.length >= 12 && files.length <= 1600);
  assert.equal(new Set(files.map(name => name.toLowerCase())).size, files.length);
  for (const name of files) {
    assert.ok(name.length <= 128);
    assert.match(name, /^(?:@?[\w-][\w.-]*\/)+[\w-][\w.-]*\.[mc]?js$/);
  }
});

async function fixture(t, {duration = 20, cancel = false} = {}) {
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
  const stats = {peak: 0, reads: 0, opened: 0, closed: 0};
  const open = fs.open;
  let now = 0;
  t.mock.method(performance, 'now', () => now);
  t.mock.method(fs, 'open', async (file, mode) => {
    assert.equal(mode, 'r');
    assert.equal(path.dirname(file), base);
    const handle = await open(file, mode);
    stats.opened++;
    stats.peak = Math.max(stats.peak, stats.opened - stats.closed);
    return {
      async read(buffer, offset, count, position) {
        assert.deepEqual([buffer.length, offset, count, position], [4096, 0, 4096, 0]);
        stats.reads++;
        now += duration;
        if (cancel) controller.abort();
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

test('a slow sample continues at most two files at a time and closes every handle', async t => {
  const {run, stats, files} = await fixture(t);
  await run();
  assert.equal(stats.reads, files.length);
  assert.ok(stats.peak > 0 && stats.peak <= 2);
  assert.equal(stats.opened, stats.closed);
});

for (const [name, options] of [['cancellation', {cancel: true}], ['time limit', {duration: 45_001}]]) {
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
  for (const value of ['{', JSON.stringify(Array(16).fill('../user.js')), JSON.stringify(Array(1601).fill(files[0]))]) {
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
