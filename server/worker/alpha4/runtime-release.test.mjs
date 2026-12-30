import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {resolve} from 'node:path';
import test from 'node:test';
import {fileURLToPath, pathToFileURL} from 'node:url';

const release = '0.4.0-rc.1';
const root = process.env.MAIMI_TEST_DSH_ROOT || fileURLToPath(new URL('../dsh/', import.meta.url));
const read = name => JSON.parse(readFileSync(resolve(root, name), 'utf8'));
const lock = read('package-lock.json');
const entries = Object.entries(lock.packages).filter(([name]) => name.startsWith('node_modules/@deepseek-ai/dsh'));

test('the worker and all official DSH dependencies use the reviewed npm release', () => {
  const app = read('package.json');
  assert.equal(app.version, release);
  assert.equal(lock.version, release);
  assert.equal(lock.packages[''].version, release);
  assert.deepEqual(lock.packages[''].dependencies, app.dependencies);
  assert.equal(entries.length, 382);
  for (const [key, pkg] of entries) {
    const name = key.slice('node_modules/'.length);
    assert.equal(pkg.version, release, name);
    assert.equal(pkg.resolved, 'https://registry.npmjs.org/' + name + '/-/' + name.split('/')[1] + '-' + release + '.tgz');
    assert.match(pkg.integrity, /^sha512-[0-9A-Za-z+/]{86}==$/);
  }
});

test('company plugin engines and workspace client follow the same release', () => {
  for (const plugin of ['company-ui', 'managed/r73', 'managed/r73/genui']) {
    assert.equal(read('plugins/' + plugin + '/package.json').engines.dsh, release);
  }
  assert.equal(read('../personal-cloud/workspace-client/package.json').version, release);
});

const linux = {skip: !process.env.MAIMI_TEST_DSH_ROOT || process.platform !== 'linux'};
test('installed Linux worker has all applicable packages and the official workspace client', linux, () => {
  const skipped = [];
  for (const [key, pkg] of entries) {
    if (pkg.optional && pkg.os && !pkg.os.includes('linux')) {
      skipped.push(key);
      continue;
    }
    assert.equal(read(key + '/package.json').version, release, key);
  }
  assert.deepEqual(skipped, ['node_modules/@deepseek-ai/dsh-cua-macos']);
  assert.deepEqual(readFileSync(resolve(root, '../personal-cloud/workspace-client/client.js')),
    readFileSync(resolve(root, 'node_modules/@deepseek-ai/dsh-api-workspace-controller/lib/client.js')));
});

test('promoted foreground commands render a background job without starting an extra shell', linux, async () => {
  const runtime = createRequire(resolve(root, 'package.json'));
  const {apply} = await import(pathToFileURL(runtime.resolve('@deepseek-ai/dsh-tool-pwsh')));
  let tool;
  apply({
    tools: {register(t) { tool = t; }},
    systemPrompt: {section() {}, getSectionOrder() { return 0; }},
    shellEnv: {collect() { return {}; }},
    shell: {execute() { assert.fail('presentation must not execute a command'); }}
  }, {enableRunInBackground: false});
  assert.equal(tool.name, 'pwsh');
  const card = tool.presentResult({command: 'Write-Output test'}, {
    value: {kind: 'promoted', jobId: 'job-11', timeoutMs: 500, output: 'fixture'},
    content: [{type: 'text', text: '[still running after 500ms; moved to background job job-11]'}]
  });
  assert.equal(card.card, 'generic');
  assert.match(card.content[0].text, /background job job-11/);
});
