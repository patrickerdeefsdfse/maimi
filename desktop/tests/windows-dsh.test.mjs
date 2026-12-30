import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const root = process.env.MAIMI_TEST_DSH_ROOT;
const options = { skip: !root || process.platform !== 'win32' };
const command = "Write-Output 'maimi-pwsh-ok'";

async function fixture() {
  const runtime = createRequire(resolve(root, 'package.json'));
  const { apply } = await import(pathToFileURL(runtime.resolve('@deepseek-ai/dsh-tool-pwsh')));
  let tool, calls = 0;
  apply({
    tools: { register(t) { tool = t; } },
    systemPrompt: { section() {}, getSectionOrder() { return 0; } },
    shellEnv: { collect() { return {}; } },
    shell: {
      resolve(spec) { return { ...spec, workdir: root }; },
      async execute(spec) {
        calls++;
        assert.equal(spec.command, command);
        const text = execFileSync('pwsh.exe', ['-NoLogo', '-NoProfile', '-NonInteractive', '-Command', command],
          { cwd: spec.workdir, encoding: 'utf8', timeout: 30000, windowsHide: true });
        return { result: async () => ({
          exitCode: 0, signal: null, timedOut: false, aborted: false, timeoutMs: 30000,
          stdout: { text, truncated: false }, stderr: { text: '', truncated: false }
        }) };
      }
    }
  }, { enableRunInBackground: false });
  assert.equal(tool.name, 'pwsh');
  return {
    tool,
    call: args => tool.execute(args, { signal: new AbortController().signal, callId: 'fixture' }),
    count: () => calls
  };
}

for (const args of [{ command }, { command, description: 'Print a local test value' }]) {
  test(args.description ? 'pwsh accepts an explicit description' : 'pwsh accepts an omitted description', options, async () => {
    const shell = await fixture();
    const result = await shell.call(args);
    assert.equal(result.exitCode, 0);
    assert.equal(result.stdout.text.trim(), 'maimi-pwsh-ok');
    assert.equal(shell.count(), 1);
  });
}

for (const key of ['description', 'command']) {
  test('pwsh rejects blank ' + key + ' before execution', options, async () => {
    const shell = await fixture();
    await assert.rejects(shell.call({ command, description: 'Print a local test value', [key]: '   ' }), new RegExp(key));
    assert.equal(shell.count(), 0);
  });
}

test('pwsh shows a promoted foreground command as a background job', options, async () => {
  const shell = await fixture();
  const job = { kind: 'promoted', jobId: 'job-11', timeoutMs: 500, output: 'fixture' };
  const result = shell.tool.presentResult({ command }, {
    value: job, content: [{ type: 'text', text: '[still running after 500ms; moved to background job job-11]' }]
  });
  assert.equal(result.card, 'generic');
  assert.match(result.content[0].text, /background job job-11/);
  assert.equal(shell.count(), 0);
});
