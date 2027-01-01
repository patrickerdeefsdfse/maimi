import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';

const script = name => readFileSync(new URL('../scripts/' + name + '.nsh', import.meta.url), 'utf8')
  .replaceAll('\r\n', '\n');
const stage = script('stage-installer-files');
const commit = script('install-files');
const wizard = script('installer-ui');

function between(text, start, end) {
  const from = text.indexOf(start);
  const to = text.indexOf(end, from + start.length);
  assert.ok(from >= 0 && to > from, 'Missing section between ' + start + ' and ' + end);
  return text.slice(from, to);
}

test('Only a validated empty or missing target gets the fresh install progress budget', () => {
  const validation = between(wizard, 'Function MaimiValidateDestination', 'FunctionEnd');
  assert.match(validation, /StrCpy \$maimiFreshInstall 0[\s\S]*?PathIsDirectoryEmptyW[\s\S]*?newDestination:\s+StrCpy \$maimiFreshInstall 1/);
  assert.equal(validation.match(/StrCpy \$maimiFreshInstall 1/g).length, 1);
  assert.match(stage, /StrCpy \$maimiExtractLimit 7000\s+StrCmp \$maimiFreshInstall 1 0 \+2\s+StrCpy \$maimiExtractLimit 9500/);
  assert.match(commit, /Call MaimiValidateDestination\s+IfErrors MaimiTargetChanged/);
  assert.match(commit, /StrCmp \$maimiExtractLimit 9500 MaimiComparePrevious[\s\S]*?0x402 7500 0[\s\S]*?MaimiComparePrevious:\s+Push ""\s+Call MaimiRetireTree/);
  assert.doesNotMatch(commit, /StrCpy \$maimiExtractLimit/);
});

test('Small writes and transferred bytes both advance extraction using one I/O sample', () => {
  const monitor = between(stage, 'MaimiMonitorWait:', 'MaimiMonitorDone:');
  assert.equal(monitor.match(/GetProcessIoCounters/g).length, 1);
  assert.match(monitor, /\*\$0\(l,l\.r8,l,l,l\.r5,l\)/);
  assert.match(monitor, /MulDiv\(i r8, i 6000, i \$\{MAIMI_PAYLOAD_ENTRIES\}/);
  assert.match(monitor, /MulDiv\(i r6, i 4000, i \$\{MAIMI_PAYLOAD_KIB\}/);
  assert.match(monitor, /IntOp \$6 \$6 \+ \$9[\s\S]*?IntOp \$6 \$maimiExtractLimit - 1/);
  assert.match(monitor, /\$7 MiB.*写入 \$8 次/);
  assert.doesNotMatch(monitor, /\b(?:FindFirst|FindNext|FileOpen|Exec|Sleep|Delete|RMDir)\b/);
});

test('Silent fallback and error handling stay independent of progress', () => {
  assert.match(stage, /IfSilent MaimiSilentExtract[\s\S]+?MaimiSilentExtract:\s+!endif\s+nsExec::ExecToStack/);
  assert.match(stage, /GetExitCodeProcess[\s\S]*?StrCmp \$R2 "0" 0 MaimiStageDiscard[\s\S]*?0x402 \$maimiExtractLimit 0/);
  assert.match(commit, /MaimiRetireComplete:[\s\S]*?0x402 9900 0/);
  assert.doesNotMatch(stage + commit, /0x402 10000 0/);
  assert.match(wizard, /!macro customInstall\n[\s\S]*?0x402 10000 0/);
});
