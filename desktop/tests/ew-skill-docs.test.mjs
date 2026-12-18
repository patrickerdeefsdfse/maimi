import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {test} from 'node:test';
import {EW_KEYS} from '../shell/maimi/ew-bridge.mjs';
import {setup} from '../shell/maimi/ew-tools.mjs';

const sheets = ['search_datasheets', 'read_datasheet'];
const parts = ['categories', 'search_materials', 'component_detail', ...sheets];
const alternates = [...parts, 'search_replacements'];
const sources = ['list_repos', 'search_kb'];
const expected = new Map([
  ['material-selection', alternates],
  ['material-alternatives', alternates],
  ['datasheet-assistant', sheets],
  ['bom-draft', parts],
  ['bom-optimization', alternates],
  ['component-compare', parts],
  ['enterprise-knowledge', sources],
  ['ew-case-search', sources],
  ['technical-research', [...alternates, ...sources]],
  ['knowledge-authoring', ['list_write_targets', 'prepare_basic_document', 'prepare_insert_rows', 'prepare_blueprint']],
]);

test('EW slash skills load the same instructions on both clients and reference only their own actions', async () => {
  assert.deepEqual(EW_KEYS, new Set(expected.keys()));
  const actions = new Set([...expected.values()].flat());
  for (const [key, supported] of expected) {
    const desktop = await readFile(new URL('../shell/maimi/ew-skills/'+key+'/SKILL.md', import.meta.url), 'utf8');
    const cloud = await readFile(new URL('../../server/worker/dsh/toolkit/skills/'+key+'/SKILL.md', import.meta.url), 'utf8');
    assert.equal(cloud, desktop, key);
    const body = cloud.split(/\r?\n---\r?\n/)[1];
    const names = [...body.matchAll(/\x60([a-z_-]+)\x60/g)].map(match => match[1]);
    assert.deepEqual(new Set(names.filter(n => EW_KEYS.has(n))), new Set([key]), key);
    assert.deepEqual(new Set(names.filter(n => actions.has(n))), new Set(supported), key);
  }
});

test('the native EW provider loads one granted skill and rejects stale selections after withdrawal', async t => {
  let granted = [];
  const base = 'http://127.0.0.1:35555/v1';
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, base + '/ew/catalog');
    assert.equal(options.method, 'GET');
    return Response.json({items: granted.map(plugin_key => ({plugin_key}))});
  });
  let provider;
  const control = new AbortController();
  const ctx = {
    skills: {registerProvider(factory) { provider = factory(control); }},
    effect(fn) { fn(); },
  };
  const env = process.env;
  try {
    process.env = {MAIMI_LOCAL_MODEL_TOKEN: 'fixture-only'};
    setup(ctx, base, (_ctx, definition) => definition, class {publish() {}});
  } finally {
    process.env = env;
  }
  const descriptions = new Set();
  for (const key of expected.keys()) {
    granted = [key];
    const {candidates} = await provider.list();
    assert.deepEqual(candidates.map(item => item.name), [key]);
    const item = candidates[0];
    const loaded = await provider.get(item);
    assert.equal(loaded.name, key);
    assert.ok(loaded.invocation.userInvocable);
    assert.ok(loaded.description && loaded.content.includes('mcp__maimi__load_tools'));
    descriptions.add(loaded.description);
    granted = [];
    assert.deepEqual((await provider.list()).candidates, []);
    assert.equal(await provider.get(item), undefined);
  }
  assert.equal(descriptions.size, expected.size);
});
