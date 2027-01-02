// Optional read-through source pack for the pinned desktop DSH runtime.
// Only the worker loads this file. Resolution stays with Node. Only original
// bundled module URLs are eligible, never profile or managed plugin sources.
import fs from 'node:fs';
import path from 'node:path';
import {pathToFileURL, fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import {gunzipSync} from 'node:zlib';
import * as Module from 'node:module';

const expected = '241579e1912dedbf7e64c5005afd286e7c545245355e85ff97302069059cf240';
const archive = new URL('./host-assets.bin',import.meta.url);
const base = path.join(import.meta.dirname,'../dsh');
const maxBytes = 7 * 1024 * 1024;
const expanded = 22_462_552;
const noop = () => {};
const sampleLimit = 64;
const slowReadMs = 2;
const slowReadCount = 4;

// A modified, missing, linked or inaccessible file takes Node's normal path.
// The authenticated bytes have the same URL and format that Node resolved,
// so relative imports, require(), exports maps and module identity still work.
function fromPack(prefix,bytes,stamp) {
  const split = bytes.indexOf(10);
  if (split < 0 || split > 256 * 1024) return;
  const rows = JSON.parse(bytes.toString('utf8',0,split));
  const slots = new Map();
  let at = split + 1;
  for (const [name,length] of rows) {
    if (!/^(?:@?[\w-][\w.-]*\/)+[\w-][\w.-]*\.[mc]?js$/.test(name)
        || !Number.isSafeInteger(length) || length < 0) return;
    slots.set(prefix + name,{at,length});
    at += length;
  }
  if (slots.size !== 1604 || at !== bytes.length) return;
  return (url,format) => {
    const slot = slots.get(url);
    if (!slot) return;
    let meta;
    try { meta = fs.lstatSync(fileURLToPath(url)); } catch { return; }
    if (meta.isFile() && meta.size === slot.length && meta.mtimeMs <= stamp) {
      return {shortCircuit:true,format,source:bytes.toString('utf8',slot.at,slot.at + slot.length)};
    }
  };
}

function readPack(prefix) {
  try {
    const file = fs.lstatSync(archive);
    if (!file.isFile() || file.size > maxBytes || file.size < 1 || fs.realpathSync.native(base) !== base) return;
    const bytes = gunzipSync(fs.readFileSync(archive),{maxOutputLength:expanded});
    if (bytes.length === expanded && createHash('sha256').update(bytes).digest('hex') === expected)
      return fromPack(prefix,bytes,file.mtimeMs);
  } catch { /* Optional optimization. Node retains its normal loader. */ }
}

// Warm systems already start cheaply through Node's native path. Probe only
// four small, fixed entry points the host needs anyway. Never load code here.
function coldStorage(root) {
  const scope = path.join(root,'node_modules','@deepseek-ai');
  const start = performance.now();
  for (const unit of ['dsh-error','dsh-brand','dsh-lazy-require','dsh-session-search']) {
    const name = path.join(scope,unit,'lib','index.js');
    const entry = fs.lstatSync(name);
    if (!entry.isFile() || entry.size > 4096 || fs.realpathSync.native(name) !== name) return;
    const fd = fs.openSync(name,'r');
    fs.closeSync(fd);
    if (performance.now() - start >= 3) return true;
  }
  return false;
}

export function useStartupSources(runtimeRoot) {
  try {
    if (runtimeRoot !== base || process.platform !== 'win32'
        || process.versions.node !== '24.22.3' || !Module.registerHooks
        || process.execArgv.some(arg => arg.startsWith('--preserve-symlinks'))) return noop;
    const file = fs.lstatSync(archive);
    if (!file.isFile() || file.size > maxBytes || file.size < 1) return noop;
    if (fs.realpathSync.native(base) !== base) return noop;
    const cold = coldStorage(base);
    if (cold === undefined) return noop;
    const prefix = pathToFileURL(path.join(base,'node_modules')+path.sep).href;
    let reader = cold ? readPack(prefix) : undefined;
    if (cold && !reader) return noop;
    let sampled = 0, slow = 0, closed = false;
    function release() {
      if (closed) return;
      closed = true;
      reader = undefined;
      hooks.deregister();
    }
    // Four warm entry points can hide a cold plugin tree. Measure only real
    // reads already requested by Node. Never replay a load or replace another
    // hook. Keep the same hook position when switching to the verified pack.
    const hooks = Module.registerHooks({
      load(url,context,next) {
        if (closed || !url.startsWith(prefix) || !/\.[cm]?js$/.test(url) || url.includes('?') || url.includes('#')
            || !['module','commonjs',undefined].includes(context.format)
            || Object.keys(context.importAttributes ?? {}).length) return next(url,context);
        if (reader) return reader(url,context.format) ?? next(url,context);
        const start = performance.now();
        const result = next(url,context);
        if (!closed && !reader) {
          sampled++;
          if (performance.now() - start >= slowReadMs) slow++;
          if (slow >= slowReadCount) reader = readPack(prefix);
          if (!reader && (sampled >= sampleLimit || slow >= slowReadCount)) release();
        }
        return result;
      },
    });
    return release;
  } catch {
    // This is never an authorization decision or a replacement for any
    // startup check. Old packages and unavailable packs load normally.
    return noop;
  }
}
