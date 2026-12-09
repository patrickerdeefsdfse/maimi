const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

async function sample(script) {
  const callbacks = new Map();
  const doc = {readyState: 'complete', addEventListener() {}, querySelectorAll() { return []; }};
  let reads = 0;
  const window = {
    addEventListener(type, fn) { callbacks.set(type, fn); },
    async fetch() { reads++; return {status: 200, ok: true, json: async () => ({remaining_seconds: 7200})}; }
  };
  vm.runInNewContext(script, {window, document: doc, location: {pathname: '/maimi/'},
    setTimeout() {}, clearTimeout() {}, AbortSignal, performance});
  await new Promise(resolve => setImmediate(resolve));
  callbacks.get('pageshow')({persisted: false});
  await new Promise(resolve => setImmediate(resolve));
  const firstLoad = reads;
  callbacks.get('pageshow')({persisted: true});
  await new Promise(resolve => setImmediate(resolve));
  return {firstLoad, afterRestore: reads};
}

module.exports = {sample};
if (require.main === module) {
  const script = fs.readFileSync(path.join(__dirname, '../gateway/app/web_idle.js'), 'utf8');
  sample(script).then(results => assert.deepEqual(results, {firstLoad: 1, afterRestore: 2}));
}
