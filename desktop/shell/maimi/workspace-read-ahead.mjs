import fs from 'node:fs/promises';
import path from 'node:path';

// Fixed, release-specific JS and package.json hints from an isolated desktop
// launch. The OS may reuse the pages. Runtime and profile validation stay
// with the host, which loads and executes all modules in the usual order.
const root = path.resolve(import.meta.dirname, '../dsh');
const manifest = path.join(import.meta.dirname, 'workspace-read-ahead.json');
const sample = 12;
const limit = 2800;
// Only the first page of each static entry asset is needed as an I/O hint.
// Keep the list independent of user settings, plugins and HTML contents.
const firstPaint = [
  'dsh-web-frontend/dist/index.html',
  'dsh-web-frontend/dist/assets/index-DhwETCdw.js',
  'dsh-web-frontend/dist/assets/index-B-Ft6Qw2.css',
  'dsh-client-ui-react/lib/client.react-dom-client.js',
  'dsh-client-ui-react/lib/client.react.js',
  'dsh-client-ui-react/lib/client.react-jsx-runtime.js',
  'dsh-client-ui-react/lib/client.react-dom.js',
  'dsh-client-ui-react/lib/client.react-virtual.js',
  'dsh-client-ui-react/lib/client.rolldown-runtime.js',
];

export async function readAheadWorkspace(runtimeRoot, signal) {
  if (runtimeRoot !== root || signal.aborted) return;
  const deadline = performance.now() + 65_000;
  const active = () => !signal.aborted && performance.now() < deadline;
  try {
    const meta = await fs.lstat(manifest);
    if (!active() || !meta.isFile() || meta.size > 160 * 1024) return;
    const files = JSON.parse(await fs.readFile(manifest, 'utf8'));
    if (!Array.isArray(files) || files.length < sample || files.length > limit) return;

    // Only follow real directories below the packaged runtime. Sharing these
    // checks between lanes avoids walking each package tree for every file.
    const directories = new Map();
    async function checkDirectory(dir) {
      if (dir !== root) await directory(path.dirname(dir));
      if (!active() || !(await fs.lstat(dir)).isDirectory()) throw Error();
    }
    function directory(dir) {
      if (!directories.has(dir)) directories.set(dir, checkDirectory(dir));
      return directories.get(dir);
    }
    let next = 0;
    let stopped = false;
    async function hint(file, page) {
      await directory(path.dirname(file));
      if (!active() || !(await fs.lstat(file)).isFile()) throw Error();
      if (!active()) return;
      const handle = await fs.open(file, 'r');
      try {
        if (active()) await handle.read(page, 0, page.length, 0);
      } finally {
        await handle.close();
      }
    }
    async function lane(end) {
      const page = Buffer.alloc(4096);
      while (!stopped && active() && next < end) {
        const name = files[next++];
        if (typeof name !== 'string' || name.length > 128 || !/(?:\.[mc]?js|\/package\.json)$/.test(name)
            || !name.split('/').every(part => /^@?[\w-][\w.-]*$/.test(part))) throw Error();
        await hint(path.join(root, 'node_modules', name), page);
      }
    }
    // Reserve the hint lanes for the plugin loader first. The browser only
    // needs these fixed files after the local service becomes available.
    let assetIndex = 0;
    async function assets() {
      const scope = path.join(root, 'node_modules', '@deepseek-ai');
      const page = Buffer.alloc(4096);
      while (!stopped && active() && assetIndex < firstPaint.length) {
        const asset = firstPaint[assetIndex++];
        // The main manifest has already completed. Skip overlapping JS hints
        // while still preloading CSS and any new bundled entry points.
        if (files.includes('@deepseek-ai/' + asset)) continue;
        // An asset may have been renamed in an upstream RC.
        await hint(path.join(scope, asset), page).catch(() => {});
      }
    }
    try {
      // On repeat launches the sample usually takes only a few milliseconds.
      // Check the representative sample on two lanes. A slow, cold start can
      // use three lanes, leaving one default worker for sign-in and shell I/O.
      const start = performance.now();
      await Promise.all([lane(sample), lane(sample)]);
      if (performance.now() - start < 20) return;
      await Promise.all([lane(files.length), lane(files.length), lane(files.length)]);
      if (active()) await Promise.all([assets(), assets()]);
    } finally {
      stopped = true;
    }
  } catch {
    // Optional hint only. A missing file, linked directory or read failure
    // must never affect sign-in or change the host's own error handling.
  }
}
