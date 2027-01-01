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

// A modified, missing, linked or inaccessible file takes Node's normal path.
// The authenticated bytes have the same URL and format that Node resolved,
// so relative imports, require(), exports maps and module identity still work.
function fromPack(root,bytes,stamp) {
  const split = bytes.indexOf(10);
  if (split < 0 || split > 256 * 1024) return noop;
  const rows = JSON.parse(bytes.toString('utf8',0,split));
  const slots = new Map();
  let at = split + 1;
  const prefix = pathToFileURL(path.join(root,'node_modules')+path.sep).href;
  for (const [name,length] of rows) {
    if (!/^(?:@?[\w-][\w.-]*\/)+[\w-][\w.-]*\.[mc]?js$/.test(name)
        || !Number.isSafeInteger(length) || length < 0) return noop;
    slots.set(prefix + name,{at,length});
    at += length;
  }
  if (slots.size !== 1604 || at !== bytes.length) return noop;
  const hooks = Module.registerHooks({
    load(url,context,next) {
      const slot = slots.get(url);
      if (slot && ['module','commonjs',undefined].includes(context.format)
          && !Object.keys(context.importAttributes ?? {}).length) {
        let meta;
        try { meta = fs.lstatSync(fileURLToPath(url)); } catch { /* let Node report the original error */ }
        if (meta?.isFile() && meta.size === slot.length && meta.mtimeMs <= stamp) {
          return {shortCircuit:true,format:context.format,source:bytes.toString('utf8',slot.at,slot.at + slot.length)};
        }
      }
      return next(url,context);
    },
  });
  return () => { hooks.deregister(); slots.clear(); bytes = null; };
}

// Warm systems already start cheaply through Node's native path. Probe only
// four small, fixed entry points the host needs anyway. Never load code here.
function coldStorage(root) {
  const scope = path.join(root,'node_modules','@deepseek-ai');
  const start = performance.now();
  for (const unit of ['dsh-error','dsh-brand','dsh-lazy-require','dsh-session-search']) {
    const name = path.join(scope,unit,'lib','index.js');
    const entry = fs.lstatSync(name);
    if (!entry.isFile() || entry.size > 4096 || fs.realpathSync.native(name) !== name) return false;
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
    if (fs.realpathSync.native(base) !== base || !coldStorage(base)) return noop;
    const bytes = gunzipSync(fs.readFileSync(archive),{maxOutputLength:expanded});
    if (bytes.length !== expanded || createHash('sha256').update(bytes).digest('hex') !== expected) return noop;
    return fromPack(base,bytes,file.mtimeMs);
  } catch {
    // This is never an authorization decision or a replacement for any
    // startup check. Old packages and unavailable packs load normally.
    return noop;
  }
}
