import {strict as assert} from 'node:assert';
import {createHash, randomUUID} from 'node:crypto';
import {chmod, link, mkdir, mkdtemp, readFile, rename, rm, symlink, truncate, unlink, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {Readable, Writable} from 'node:stream';
import {test} from 'node:test';
import {taskFileService} from '../worker/personal-cloud/task-files.mjs';

const linux = {skip: process.platform !== 'linux'};
const sha256 = data => createHash('sha256').update(data).digest('hex');

async function fixture(t) {
  const root = await mkdtemp(join(tmpdir(), 'maimi-test-output-'));
  t.after(() => rm(root, {recursive: true, force: true}));
  const session = 'session-' + randomUUID();
  const output = '/workspace/maimi-outputs/' + session.slice(8) + '-' + randomUUID();
  const path = name => join(root, output.slice('/workspace/'.length), name);
  let running = false;
  const service = taskFileService({root, busy: () => running, identity: 7});

  async function call(op, body = {}) {
    const data = Buffer.from(JSON.stringify(body));
    const req = Readable.from([data]);
    req.headers = {
      'content-length': String(data.length),
      'x-maimi-file-operation': op,
      'x-maimi-file-session': session,
      'x-maimi-file-generation': '7',
    };
    const chunks = [];
    const res = new Writable({write(chunk, enc, done) { chunks.push(chunk); done(); }});
    res.writeHead = code => assert.equal(code, 200);
    await service.handle(req, res);
    const bytes = Buffer.concat(chunks);
    return op === 'read' ? bytes : JSON.parse(bytes.toString());
  }

  async function deliver(row) {
    assert.deepEqual(Object.keys(row).sort(), ['bytes','name','path','sha256','version']);
    assert.equal(row.name, row.path.split('/').at(-1));
    assert.ok(row.path.startsWith(output + '/'));
    assert.match(row.version, /^\d+:\d+:\d+:-?\d+:-?\d+$/);
    const bytes = await call('read', row);
    assert.equal(bytes.length, row.bytes);
    assert.equal(sha256(bytes), row.sha256);
    assert.deepEqual(await call('ack', row), {saved: true});
    return bytes;
  }

  assert.deepEqual(await call('prepare', {inputs: [], output_directory: output}), {missing: []});
  return {call, path, deliver, fulfilled: service.fulfilled, setBusy(value) {running = value;}};
}

test('unpublishable items are counted without names, valid outputs survive; no files are removed', linux, async t => {
  const {call, path, deliver, fulfilled} = await fixture(t);
  await mkdir(path('a/b/c/d/e'), {recursive: true});
  await writeFile(path('a/b/c/d/结果.txt'), 'done');
  await writeFile(path('a/b/c/d/e/deep.txt'), 'deep');
  await writeFile(path('invalid\\name.txt'), 'bad');
  await mkdir(path('Templates'));
  await writeFile(path('Templates/reserved.txt'), 'reserved');
  await writeFile(path('SKILLS'), 'reserved');
  await writeFile(path('.hidden'), 'hidden');
  await writeFile(path('large'), '');
  await truncate(path('large'), 32 * 1024 ** 2 + 1);
  await writeFile(path('linked'), 'two links');
  await link(path('linked'), path('alias'));
  await symlink('linked', path('symlink'));
  const raw = Buffer.concat([Buffer.from(path('bad-')), Buffer.from([255])]);
  await writeFile(raw, 'invalid utf-8');
  const warnings = [];
  t.mock.method(console, 'warn', (...args) => warnings.push(args));
  assert.equal(await fulfilled(), false);
  const reply = await call('list');
  assert.equal(reply.files.length, 1);
  assert.equal(reply.files[0].name, '结果.txt');
  assert.deepEqual(reply.skipped, {name: 4, unsupported: 1, linked: 2, oversize: 1, depth: 1});
  assert.equal((await deliver(reply.files[0])).toString(), 'done');
  assert.equal(await fulfilled(), true);
  assert.deepEqual(await call('list'), {files: [], skipped: reply.skipped});
  assert.deepEqual(warnings, [['TASK_OUTPUT_SKIPPED', JSON.stringify(reply.skipped)]]);
  assert.equal(await readFile(path('a/b/c/d/e/deep.txt'), 'utf8'), 'deep');
  assert.equal(await readFile(path('alias'), 'utf8'), 'two links');
  assert.equal(await readFile(raw, 'utf8'), 'invalid utf-8');
  await unlink(raw);
});

test('more than 128 entries drain in 32-file batches and unacknowledged files stay pending', linux, async t => {
  const {call, path, deliver, fulfilled} = await fixture(t);
  for (let i = 0; i < 133; i++) await writeFile(path('file-' + i), String(i));
  const seen = new Set();
  for (const count of [32, 32, 32, 32, 5]) {
    const reply = await call('list');
    assert.equal(reply.files.length, count);
    assert.equal(Boolean(reply.more), count === 32);
    assert.equal(await fulfilled(), false);
    for (const row of reply.files) {
      assert.ok(!seen.has(row.name));
      seen.add(row.name);
      assert.equal(row.name, 'file-' + (await deliver(row)).toString());
    }
  }
  assert.equal(seen.size, 133);
  assert.equal(await fulfilled(), true);
  assert.deepEqual(await call('list'), {files: []});
});

test('confirmed large outputs no longer consume the next 128 MiB budget', linux, async t => {
  const {call, path, deliver, fulfilled} = await fixture(t);
  for (let i = 0; i < 5; i++) {
    await writeFile(path('chunk-' + i), '');
    await truncate(path('chunk-' + i), 32 * 1024 ** 2);
  }
  const batch = await call('list');
  assert.equal(batch.files.length, 4);
  assert.equal(batch.more, true);
  for (const row of batch.files) await deliver(row);
  assert.equal(await fulfilled(), false);
  const tail = await call('list');
  assert.equal(tail.files.length, 1);
  assert.ok(!batch.files.some(f => f.path === tail.files[0].path));
  await deliver(tail.files[0]);
  assert.equal(await fulfilled(), true);
});

test('busy, unread and replaced versions hold the workspace until their own confirmation', linux, async t => {
  const {call, path, deliver, fulfilled, setBusy} = await fixture(t);
  await writeFile(path('version.txt'), 'first');
  const [first] = (await call('list')).files;
  await call('read', first);
  assert.equal(await fulfilled(), false);
  await writeFile(path('version.txt'), 'second');
  await assert.rejects(call('read', first), /TASK_FILE_INVALID/);
  await call('ack', first);
  assert.equal(await fulfilled(), false);
  const [second] = (await call('list')).files;
  assert.equal((await deliver(second)).toString(), 'second');
  setBusy(true);
  assert.deepEqual(await call('list'), {running: true});
  assert.equal(await fulfilled(), false);
  setBusy(false);
  assert.equal(await fulfilled(), true);
});

test('unavailable output root is retained, then recovered on its original inode', linux, async t => {
  const {call, path, deliver, fulfilled} = await fixture(t);
  await writeFile(path('later.txt'), 'later');
  const dir = path('');
  await rename(dir, dir + '-pending');
  assert.equal(await fulfilled(), false);
  await mkdir(dir);
  assert.equal(await fulfilled(), false);
  await rm(dir, {recursive: true});
  await rename(dir + '-pending', dir);
  const [row] = (await call('list')).files;
  assert.equal((await deliver(row)).toString(), 'later');
  assert.equal(await fulfilled(), true);
});

test('temporary file I/O failure leaves other files deliverable and never releases early',
     {skip: linux.skip || process.getuid?.() === 0}, async t => {
  const {call, path, deliver, fulfilled} = await fixture(t);
  await writeFile(path('waiting'), 'waiting');
  await chmod(path('waiting'), 0);
  await writeFile(path('ready'), '');
  const reply = await call('list');
  assert.equal(reply.pending, true);
  assert.equal(reply.files.length, 1);
  assert.equal(reply.files[0].name, 'ready');
  await deliver(reply.files[0]);
  assert.equal(await fulfilled(), false);
  assert.deepEqual(await call('list'), {files: [], pending: true});
  await chmod(path('waiting'), 0o600);
  const [row] = (await call('list')).files;
  assert.equal((await deliver(row)).toString(), 'waiting');
  assert.equal(await fulfilled(), true);
});
