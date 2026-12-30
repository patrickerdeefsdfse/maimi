// Browser-side material receipts. No network or external dependencies.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {Blob} from 'node:buffer';

const source = readFileSync(new URL('../gateway/app/portal_theme/materials.js', import.meta.url), 'utf8');
const setup = source.indexOf('  connectForm(folderDialog, saveFolder);');
assert.ok(setup > 0);

function fixture(overrides = {}) {
  const calls = [];
  const nodes = {'#file': {accept:'.pdf,.txt'}};
  const data = Object.assign(new Blob(['12345']), {name:'评审 1.pdf'});
  const replies = {
    upload: {upload:'transfer',chunk:3,size:5,offset:0},
    'chunk/transfer/0': {offset:3}, 'chunk/transfer/1': {offset:5},
    'finish/transfer': {id:'doc',revision:1},
    'cancel/transfer': {cancelled:true},
    ...overrides
  };
  const perform = runInNewContext(source.slice(0, setup) + 'return upload; })();', {
    document:{querySelectorAll:()=>[], querySelector:q=>nodes[q] ??= {}},
    Blob, AbortController, setTimeout, clearTimeout,
    fetch:async (url, opts)=>{
      const name = url.replace('./api/', '');
      calls.push(name);
      assert.equal(opts.method, 'POST');
      assert.ok(Object.hasOwn(replies, name));
      return {ok:true, status:200, json:async()=>{
        if (replies[name] === null) throw new SyntaxError('empty response');
        return replies[name];
      }};
    }
  });
  return {calls, send:(payload={})=>perform(payload,data), nodes};
}

test('materials: send exactly two chunks, accept matching new and updated revisions', async()=>{
  for (const [payload,revision] of [[{},1],[{id:'doc',revision:5},6]]) {
    const f = fixture({'finish/transfer':{id:'doc',revision}});
    await f.send(payload);
    assert.deepEqual(f.calls, ['upload','chunk/transfer/0','chunk/transfer/1','finish/transfer']);
    assert.equal(f.nodes['#meter'].value,100);
  }
});

test('materials: inconsistent start or chunk must stop and release only the pending transfer', async()=>{
  const start = {upload:'transfer',chunk:3,size:5,offset:3};
  const bad = fixture({upload:start});
  await assert.rejects(bad.send(), /起点/);
  assert.deepEqual(bad.calls,['upload','cancel/transfer']);
  for (const value of [null, {}, {offset:2}, {offset:5}]) {
    const f = fixture({'chunk/transfer/0':value});
    await assert.rejects(f.send(),/分片/);
    assert.deepEqual(f.calls,['upload','chunk/transfer/0','cancel/transfer']);
    assert.equal(f.nodes['#meter'].value,0);
  }
});

test('materials: empty or mismatched finish never signals success or auto-retries the upload', async()=>{
  for (const value of [null,{}, {id:'another',revision:6}, {id:'doc',revision:5}]) {
    const f = fixture({'finish/transfer':value});
    await assert.rejects(f.send({id:'doc',revision:5}), /未能确认附件/);
    assert.deepEqual(f.calls,['upload','chunk/transfer/0','chunk/transfer/1','finish/transfer','cancel/transfer']);
  }
});
