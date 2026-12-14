import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {join} from 'node:path';
import {TARGET} from '../shell/maimi/native-build.mjs';
import {VERSIONS} from '../shell/maimi/managed-plugin-source/policy.mjs';
import {DESKTOP_HOST_PROTOCOL_VERSION} from '../shell/src/host-protocol.ts';

const readJson=filename=>JSON.parse(readFileSync(new URL(filename,import.meta.url)));
const current=readJson('../deps/current-windows.json');
const shell=readJson('../shell/package.json');
test('official Windows build identity agrees across the enterprise shell and managed plugins',()=>{
  assert.equal(current.release,TARGET.version);
  assert.equal(current.release,VERSIONS.dsh);
  assert.equal(current.release,shell.dependencies['@deepseek-ai/dsh-api-gateway']);
  assert.equal(current.tagCommit,TARGET.tagCommit);
  assert.equal(current.binaryCommit,TARGET.binaryCommit);
  assert.equal(current.officialInstaller.sha256,TARGET.installerSha256);
  assert.equal(current.releaseMetadata.pnpmVersion,TARGET.pnpm);
  assert.equal(current.releaseMetadata.hostProtocolVersion,DESKTOP_HOST_PROTOCOL_VERSION);
  assert.equal(new URL(current.officialInstaller.url).origin,'https://download.deepseek.com');
  assert.equal(Buffer.from(current.officialInstaller.sha512,'base64').length,64);
  assert.equal(shell.dshDesktopUpdateChannel,'stable');
});
const root=process.env.MAIMI_TEST_DSH_ROOT;
test('materialized Desktop peer, release and package manifests match the pinned Windows installer',{skip:!root},()=>{
  const sha=name=>createHash('sha256').update(readFileSync(join(root,name))).digest('hex');
  assert.equal(sha('package.json'),current.releaseMetadata.runtimeManifestSha256);
  assert.equal(sha('node_modules/@deepseek-ai/dsh-desktop-host/package.json'),current.releaseMetadata.hostManifestSha256);
  const metadata=JSON.parse(readFileSync(join(root,'desktop-runtime.json')));
  assert.equal(metadata.release.version,current.release);
  for(const key of ['hostProtocolVersion','nodeVersion','pnpmVersion']){
    assert.equal(metadata.release[key],current.releaseMetadata[key]);
  }
  for(const name of ['dsh','dsh-app-boot','dsh-host-authentication-desktop','dsh-desktop-host','dsh-web-app','dsh-office-kit']){
    assert.equal(JSON.parse(readFileSync(join(root,'node_modules/@deepseek-ai',name,'package.json'))).version,current.release);
  }
  const deps=JSON.parse(readFileSync(join(root,'package.json'))).dependencies;
  assert.equal(deps['@deepseek-ai/cordis'],shell.dependencies['@deepseek-ai/cordis']);
});
