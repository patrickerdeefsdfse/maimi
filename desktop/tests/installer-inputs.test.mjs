import assert from 'node:assert/strict';
import fs from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {test} from 'node:test';
import {checkInstallerInputs} from '../scripts/compact-payload.mjs';

function fixture(t) {
  const dir = fs.mkdtempDisposableSync(path.join(tmpdir(), 'maimi-installer-test-'));
  t.after(() => dir.remove());
  const packed = path.join(dir.path, 'windows/win-unpacked');
  const frame = path.join(dir.path, 'installer-ui/window-frame.dll');
  const log = path.join(packed, 'resources/app/dsh/node_modules/@deepseek-ai/dsh-cua-windows/native/bin/win-x64/dsh-cua-windows.log');
  for (const file of [frame, log]) fs.mkdirSync(path.dirname(file), {recursive: true});
  return {frame, log, check: () => checkInstallerInputs(dir.path, packed)};
}

test('Windows installer checks the wizard component before compressing the application', t => {
  const {frame, check} = fixture(t);
  assert.throws(check, /window-frame\.dll/);
  fs.writeFileSync(frame, '');
  assert.throws(check, /window-frame\.dll/);
  fs.writeFileSync(frame, 'fixture');
  assert.doesNotThrow(check);
});

test('Windows packaging refuses runtime logs without deleting them', t => {
  const {frame, log, check} = fixture(t);
  fs.writeFileSync(frame, 'fixture');
  fs.writeFileSync(log, 'fixture');
  assert.throws(check, /dsh-cua-windows\.log/);
  assert.equal(fs.readFileSync(log, 'utf8'), 'fixture');
});
