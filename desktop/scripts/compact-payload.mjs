import fs from 'node:fs';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {execFile} from 'node:child_process';
import {promisify} from 'node:util';

const run = promisify(execFile);
const cuaLog = 'resources/app/dsh/node_modules/@deepseek-ai/dsh-cua-windows/native/bin/win-x64/dsh-cua-windows.log';

export function checkInstallerInputs(work, packed) {
  const frame = fs.statSync(path.join(work, 'installer-ui/window-frame.dll'), {throwIfNoEntry: false});
  if (!frame?.isFile() || !frame.size) throw Error('Missing or empty installer-ui/window-frame.dll');
  if (fs.existsSync(path.join(packed, cuaLog)))
    throw Error('Found dsh-cua-windows.log in the package. Use a clean staging directory for packaging.');
}

// Keep the updater's installer blockmap. Small solid blocks compress related
// files together while bounding the amount a changed file can recompress.
async function digest(file) {
  const hash = createHash('sha512');
  for await (const block of fs.createReadStream(file)) hash.update(block);
  return hash.digest('base64');
}

export async function useCompactPayload(builderRequire, packed, x64) {
  const {NsisTarget} = builderRequire('app-builder-lib/out/targets/nsis/NsisTarget.js');
  const {nsisTemplatesDir} = builderRequire('app-builder-lib/out/targets/nsis/nsisUtil.js');
  const zip = path.join(nsisTemplatesDir, '7zip', 'x64', '7za.exe');
  // Prepare the exact payload before compiling the wizard so the progress
  // monitor receives the real uncompressed byte and entry counts.
  const stage = path.join(path.dirname(packed), 'staged-payload');
  fs.mkdirSync(stage);
  const input = path.join(stage, 'maimi-payload-x64.nsis.7z');
  await run(zip, ['a','-t7z','-mx=5','-md=8m','-ms=16m','-mmt=4','-mf=BCJ',
    '-mtc=off','-mta=off','-mtm=off','-bso0','-bsp0','-x!'+path.normalize(cuaLog),input,'.'],
    {cwd: packed, windowsHide: true});
  await run(zip, ['t','-bso0','-bsp0',input], {windowsHide:true});
  const sha512 = await digest(input);
  NsisTarget.prototype.buildAppPackage = async function (directory, arch) {
    if (path.resolve(directory) !== path.resolve(packed) || arch !== x64 || this.isWebInstaller)
      throw Error('Unexpected Windows payload target');
    if (!fs.existsSync(path.join(directory, 'resources/elevate.exe')))
      throw Error('Missing Windows installer handoff helper');
    const archive = path.join(this.outDir, 'maimi-payload-x64.nsis.7z');
    if (fs.existsSync(archive)) throw Error('Windows payload already exists');
    fs.copyFileSync(input,archive,fs.constants.COPYFILE_EXCL);
    if (await digest(archive) !== sha512) throw Error('Windows payload changed during packaging');
    return {path:archive, size:fs.statSync(archive).size, sha512};
  };
}
