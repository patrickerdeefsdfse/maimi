import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { createHash } from 'node:crypto';
import { runInNewContext } from 'node:vm';
import { crc32, deflateRawSync } from 'node:zlib';
import { maimiDocumentPart, maimiWordFallback, maimiWordView } from '../scripts/office-text-preview.mjs';

const signal = new AbortController().signal;
const identity = { absolutePath: '/workspace/demo.docx', version: 'v1', bytes: 2000 };
const file = { sessionId: 'synthetic', path: 'demo.DOCX' };
const error = { code: 'document-render/failed', details: { reason: 'failed' } };
const marker = '<w:t>MANUAL-DOCX-TEST: Apple 7, Orange 4, Total 11.</w:t>';

// Small deterministic ZIP fixtures; no office suite, disk, or private document required.
function zip(body, { flags = 0, method = 8, badCrc = false, badSize = false, extra } = {}) {
  const entries = [['[Content_Types].xml', '<Types/>'], ['word/document.xml', body]];
  if (extra) entries.push([extra, 'extra']);
  const local = [], directory = [];
  let offset = 0;
  for (const [name, value] of entries) {
    const nameBytes = Buffer.from(name);
    const data = Buffer.from(value);
    const compressed = method ? deflateRawSync(data) : data;
    const record = Buffer.alloc(30), central = Buffer.alloc(46);
    record.writeUInt32LE(0x04034b50);
    record.writeUInt16LE(20, 4);
    record.writeUInt16LE(flags, 6);
    record.writeUInt16LE(method, 8);
    record.writeUInt32LE(badCrc ? 0 : crc32(data), 14);
    record.writeUInt32LE(compressed.length, 18);
    record.writeUInt32LE(badSize ? 1 : data.length, 22);
    record.writeUInt16LE(nameBytes.length, 26);
    central.writeUInt32LE(0x02014b50);
    record.copy(central, 6, 4, 30);
    central.writeUInt32LE(offset, 42);
    local.push(record, nameBytes, compressed);
    directory.push(central, nameBytes);
    offset += 30 + nameBytes.length + compressed.length;
  }
  const end = Buffer.alloc(22);
  end.writeUInt32LE(0x06054b50);
  end.writeUInt16LE(entries.length, 8);
  end.writeUInt16LE(entries.length, 10);
  end.writeUInt32LE(Buffer.concat(directory).length, 12);
  end.writeUInt32LE(offset, 16);
  return Buffer.concat([...local, ...directory, end]);
}

test('DOCX main part accepts stored and deflated synthetic Word content', async () => {
  for (const method of [0, 8]) {
    const content = zip(marker, { method });
    assert.equal(await maimiDocumentPart(content, signal), marker);
  }
});

test('unsupported, protected, incomplete and oversized DOCX parts preserve the conversion failure', async () => {
  for (const data of [
    Buffer.from('not a ZIP'), zip(marker, { flags: 1 }), zip(marker, { method: 99 }),
    zip(marker, { badCrc: true }), zip(marker, { badSize: true }), zip(marker).subarray(0, -1),
    zip(marker, { extra: 'word/document.xml' }), zip(marker, { extra: 'word/vbaProject.bin' }),
    zip('<!DOCTYPE document>' + marker), zip('a'.repeat(2 * 1024 * 1024 + 1)),
  ]) await assert.rejects(maimiDocumentPart(data, signal));
});

test('fallback requires conversion failure, known small DOCX and authorized complete same-version bytes', async () => {
  let reads = 0;
  const files = { readBytes: async () => { reads++; return { ok: false }; } };
  for (const failure of [null, { code: 'denied' }, ...['busy', 'invalid-document', 'source-changed', 'input-too-large']
    .map(reason => ({ ...error, details: { reason } }))]) {
    assert.equal(await maimiWordFallback(files, file, signal, identity, failure), undefined);
  }
  for (const path of ['demo.xlsx', 'demo.pptx', 'demo.pdf', 'demo.doc', 'demo.docm']) {
    assert.equal(await maimiWordFallback(files, { ...file, path }, signal, identity, error), undefined);
  }
  for (const bytes of [null, 0, 8 * 1024 * 1024 + 1]) {
    assert.equal(await maimiWordFallback(files, file, signal, { ...identity, bytes }, error), undefined);
  }
  await assert.rejects(maimiWordFallback(files, file, AbortSignal.abort(), identity, error), { name: 'AbortError' });
  assert.equal(reads, 0);
  assert.equal(await maimiWordFallback(files, file, signal, identity, error), undefined);
  assert.equal(reads, 1);

  const controller = new AbortController();
  const interrupted = { readBytes: async () => { controller.abort(); return { ok: false }; } };
  await assert.rejects(maimiWordFallback(interrupted, file, controller.signal, identity, error), { name: 'AbortError' });
});

const jsx = (type, props) => ({ type, props });
test('DOCX preview revalidates a DSH 0.4 local location and never reads a remote path as local', async t => {
  const content = zip(marker);
  const metadata = { ...identity, bytes: content.length };
  const calls = [];
  const local = {
    readBytes: async (session,location,options,abort) => {
      calls.push([session,location,options,abort]);
      return {ok:true,value:{...metadata,eof:true,offset:0,data:content}};
    },
    stat: async (session,location,abort) => {
      calls.push([session,location,abort]);
      return {ok:true,value:metadata};
    },
  };
  const ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
  const text = {namespaceURI:ns,localName:'t',textContent:'示例段落'};
  const body = {namespaceURI:ns,localName:'body',firstElementChild:text};
  const previous = globalThis.DOMParser;
  globalThis.DOMParser = class {
    parseFromString() {
      return {documentElement:{namespaceURI:ns,localName:'document',children:[body]}};
    }
  };
  t.after(()=>{if (previous) globalThis.DOMParser=previous; else delete globalThis.DOMParser});
  assert.equal(await maimiWordFallback(local,{...file,hostId:'fixture-remote'},signal,metadata,error),undefined);
  assert.equal(calls.length,0);
  assert.equal((await maimiWordFallback(local,file,signal,metadata,error))?.value.maimiWord.text,'示例段落');
  const location = {path:file.path};
  assert.deepEqual(calls,[[file.sessionId,location,{},signal],[file.sessionId,location,signal]]);
});
test('Word preview exposes plain text, partial-content notice and explicit retry', () => {
  let attempts = 0;
  const text = '<strong>Apple 7</strong>';
  const { props: { children: [notice, body] } } = maimiWordView({ text, truncated: true }, () => attempts++, jsx);
  assert.equal(body.props.children, text);
  assert.match(notice.props.children[0], /部分正文/);
  assert.equal(attempts, 0);
  notice.props.children[1].props.onClick();
  assert.equal(attempts, 1);
});

// A full packaged runtime checks its seal. A staged copy may exercise the modified handlers before sealing.
const root = process.env.MAIMI_PREVIEW_STAGE || process.env.MAIMI_TEST_DSH_ROOT;
const relative = name => 'node_modules/@deepseek-ai/dsh-client-ui-' + name + '/lib/client.js';
const client = name => readFileSync(join(root, relative(name)), 'utf8');
function fragment(name, start, end) {
  const source = client(name);
  const i = source.indexOf(start);
  const j = source.indexOf(end, i + start.length);
  assert.ok(i >= 0 && j > i);
  return source.slice(i, j);
}
test('sealed desktop runtime includes all three preview modules', { skip: !process.env.MAIMI_TEST_DSH_ROOT || !!process.env.MAIMI_PREVIEW_STAGE }, () => {
  const manifest = JSON.parse(readFileSync(join(root, 'desktop-runtime.json')));
  for (const name of ['sidebar-documentpreview', 'open-in-app', 'deliverables']) {
    const bytes = readFileSync(join(root, relative(name)));
    const entry = manifest.files.find(f => f.path === relative(name));
    assert.equal(bytes.length, entry.bytes);
    assert.equal(createHash('sha256').update(bytes).digest('hex'), entry.sha256);
  }
});

test('staged office renderer leaves PDF success intact, falls back only on foreground failures', { skip: !root }, async () => {
  const part = fragment('sidebar-documentpreview', 'const convert=async(file,signal,priority,identity)', 'const createCache=');
  let attempts = 0;
  const pdf = { ok: true, value: { data: Buffer.from('%PDF') } };
  let response = pdf;
  const text = { ok: true, value: { maimiWord: { text: marker } } };
  const files = {};
  const convert = runInNewContext(part + 'convert', {
    scope: { remote: { officeKit: { render: async () => response }, workspaceFiles: files } },
    maimiWordFallback: async (...args) => {
      assert.deepEqual(args, [files, file, signal, identity, error]);
      attempts++;
      return text;
    },
    conversionErrorKey: reason => reason, t: key => key,
  });
  assert.equal(await convert(file, signal, 'foreground', identity), pdf);
  response = { ok: false, error };
  await assert.rejects(convert(file, signal, 'background', identity), /failed/);
  assert.equal(attempts, 0);
  assert.equal(await convert(file, signal, 'foreground', identity), text);
  assert.equal(attempts, 1);

  const render = fragment('sidebar-documentpreview', 'function OfficeFallbackBody(props)', 'function OfficeBody(props)');
  const fallback = runInNewContext(render + 'OfficeFallbackBody', {
    maimiWordView, react_jsx_runtime: { jsx }, react: { useEffect() {} },
  });
  const result = fallback({
    useTabInfo: () => ({ tab: { id: 'demo' } }), content: { kind: 'renderer', revision: 3 },
    useStore: pick => pick({ byTab: { demo: { file: text.value, revision: 3 } } }),
  });
  assert.equal(result.props.children[1].props.children, marker);
});

test('staged file menu keeps reveal, supports retry and default application only on user choice', { skip: !root }, () => {
  const source = fragment('open-in-app', 'function OpenTargetButton(props)', 'function OpenInAppAction(props)');
  const open = runInNewContext(source + 'OpenTargetButton', {
    react_jsx_runtime: { jsx, jsxs: jsx },
    react: { useState: value => [value, () => {}], useCallback: fn => fn },
    useOpenTargetGesture: execute => ({ pending: false, act: execute }),
    _deepseek_ai_dsh_client_ui_primitives_client: {}, OpenTargetButton_module_css_default: {},
  });
  const actions = [];
  const props = {
    kind: 'file', applications: [], maimiDocument: true, failed: true, t: key => key,
    refresh: () => actions.push('refresh'), execute: op => actions.push(op.kind),
  };
  const { props: menu } = open(props);
  assert.equal(menu.footer[0].id, 'reveal');
  assert.ok(menu.items.some(item => item.id === 'mm-default'));
  assert.ok(menu.items.some(item => item.id === 'mm-retry'));
  assert.equal(actions.length, 0);
  for (const id of ['reveal', 'mm-retry', 'mm-default']) menu.onSelect(id);
  assert.deepEqual(actions, ['reveal', 'refresh', 'default']);
  for (const overrides of [{ maimiDocument: false }, { failed: false }]) {
    const blocked = open({ ...props, ...overrides }).props;
    assert.ok(!blocked.items.some(item => item.id === 'mm-default'));
    blocked.onSelect('mm-default');
  }
  assert.equal(actions.length, 3);
  assert.equal(client('deliverables').match(/maimiDocument:/g).length, 2);
});

test('stalled application lookup recovers, cancels the outstanding request and ignores late answers', { skip: !root }, async () => {
  const source = fragment('open-in-app', 'const EMPTY={apps:[],loading:true,failed:false}', 'function useFileApplications(');
  let timer, answer, request;
  const states = [];
  const subscribe = runInNewContext(source + 'subscribe', {
    AbortController, setTimeout: fn => { timer = fn; }, clearTimeout() {},
    _deepseek_ai_dsh_client_store: {
      createSnapshotStore: () => ({ set: state => states.push(state), subscribe: () => () => {} }),
    },
  });
  const release = subscribe((target, signal) => new Promise(resolve => { request = signal; answer = resolve; }), 'a.xlsx', () => {});
  assert.equal(states.length, 0);
  timer();
  assert.ok(request.aborted);
  assert.equal(states[0].loading, false);
  assert.equal(states[0].failed, true);
  answer([]);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(states.length, 1);
  release();
});
