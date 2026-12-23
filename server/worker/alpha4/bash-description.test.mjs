import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import test from 'node:test';
import { pathToFileURL } from 'node:url';

// Exercise the published tool's parameter handling, without a model or network.
const root = process.env.MAIMI_TEST_DSH_ROOT;
const runtime = createRequire(root ? resolve(root, 'package.json') : new URL('../dsh/package.json', import.meta.url));
const { apply } = await import(pathToFileURL(runtime.resolve('@deepseek-ai/dsh-tool-bash')));
const command = 'printf maimi-dsh-ok';

function fixture() {
  let tool;
  let calls = 0;
  apply({
    tools: { register(t) { tool = t; } },
    get() {}, inject() {},
    systemPrompt: { section() {}, getSectionOrder() { return 0; } },
    shellEnv: { collect() { return {}; } },
    shell: {
      resolve(req) { return { ...req, workdir: '/tmp' }; },
      async execute(spec) {
        calls++;
        assert.equal(spec.command, command);
        const text = execFileSync('/bin/bash', ['--noprofile', '--norc', '-c', command],
          { cwd: spec.workdir, encoding: 'utf8', timeout: 3000 });
        return { result: async () => ({
          exitCode: 0, signal: null, timedOut: false, aborted: false, timeoutMs: 3000,
          stdout: { text, truncated: false }, stderr: { text: '', truncated: false }
        }) };
      }
    }
  }, { enableRunInBackground: false });
  assert.equal(tool.name, 'bash');
  return {
    call: args => tool.execute(args, { signal: new AbortController().signal, callId: 'fixture' }),
    count: () => calls
  };
}

for (const args of [{ command }, { command, description: 'Print local test value' }]) {
  test(args.description ? 'Bash accepts an explicit description' : 'Bash accepts an omitted description', async () => {
    const shell = fixture();
    const result = await shell.call(args);
    assert.equal(result.exitCode, 0);
    assert.equal(result.stdout.text, 'maimi-dsh-ok');
    assert.equal(shell.count(), 1);
  });
}

for (const key of ['description', 'command']) {
  test('Bash rejects blank ' + key + ' before execution', async () => {
    const shell = fixture();
    await assert.rejects(shell.call({ command, description: 'Print local test value', [key]: '   ' }), new RegExp(key));
    assert.equal(shell.count(), 0);
  });
}
