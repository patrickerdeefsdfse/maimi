import fs from 'node:fs/promises';
import path from 'node:path';

// These are the JS modules observed during a clean RC.4 desktop start, in
// first-use order. Neither a profile nor a distributed plugin supplies paths.
// The OS may reuse pages. Only the host loads, checks and executes modules.
const root = path.resolve(import.meta.dirname, '../dsh');
const manifest = path.join(import.meta.dirname, 'workspace-read-ahead.json');
const sample = 12;
const limit = 1600;

export async function readAheadWorkspace(runtimeRoot, signal) {
  if (runtimeRoot !== root || signal.aborted) return;
  const deadline = performance.now() + 45_000;
  const active = () => !signal.aborted && performance.now() < deadline;
  try {
    const meta = await fs.lstat(manifest);
    if (!active() || !meta.isFile() || meta.size > 96 * 1024) return;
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
    async function lane(end) {
      const page = Buffer.alloc(4096);
      while (!stopped && active() && next < end) {
        const name = files[next++];
        if (typeof name !== 'string' || name.length > 128 || !/\.[mc]?js$/.test(name)
            || !name.split('/').every(part => /^@?[\w-][\w.-]*$/.test(part))) throw Error();
        const file = path.join(root, 'node_modules', name);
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
    }
    try {
      // On repeat launches the sample usually takes only a few milliseconds.
      // Leave the other I/O workers available to login and the shell.
      const start = performance.now();
      await Promise.all([lane(sample), lane(sample)]);
      if (performance.now() - start < 90) return;
      await Promise.all([lane(files.length), lane(files.length)]);
    } finally {
      stopped = true;
    }
  } catch {
    // Optional hint only. A missing file, linked directory or read failure
    // must never affect sign-in or change the host's own error handling.
  }
}
