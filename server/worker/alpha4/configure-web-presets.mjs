// Adapt only the supported native configuration of the Web presets.
import assert from 'node:assert/strict';
import {readFile, writeFile, copyFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {configureWebToolCapabilities} from '../personal-cloud/managed-profile.mjs';

const root=process.argv[2] ?? '/opt/dsh';
const installed=createRequire(path.join(root,'package.json'));
const yaml=installed('yaml');
const fsPlugin=await import(pathToFileURL(installed.resolve('@deepseek-ai/dsh-tool-fs')).href);
const webFile=installed.resolve('@deepseek-ai/dsh-web-app/package.json');
const pkg=JSON.parse(await readFile(webFile,'utf8'));
const files=pkg.dsh.bundle.patch.filter(relative=>relative.startsWith('./presets/'));
assert.deepEqual(files.map(f=>path.basename(f)).sort(),['chat.patch.yml','cordis.patch.yml','minimal.patch.yml','ptc.patch.yml','standard.patch.yml']);
const parse=text=>yaml.parseDocument(text,{customTags:[{tag:'tag:yaml.org,2002:js',resolve:value=>value}]});
const blocked=new Set(['@deepseek-ai/dsh-plugin-manager/tools','@deepseek-ai/dsh-plugin-market/tools',
  '@deepseek-ai/dsh-workflow-ptc','@deepseek-ai/dsh-tool-workflow','@deepseek-ai/dsh-tool-registry-ptc']);
function disableUnavailable(rows) {
  for(const row of rows) {
    if(blocked.has(row.name))row.disabled=true;
    if(Array.isArray(row.config))disableUnavailable(row.config);
  }
}
for(const relative of files){
  const file=path.resolve(path.dirname(webFile),relative);
  const doc=parse(await readFile(file,'utf8'));
  assert.equal(doc.errors.length,0);
  const expected=doc.toJS();
  const nativeFileTools=expected[0].insert[0].config.plugins.filter(item=>item.name==='@deepseek-ai/dsh-tool-fs');
  // The native Chat preset has web access but intentionally omits file tools.
  if (expected[0].insert[0].config.id === 'chat') {
    assert.equal(nativeFileTools.length,0);
    assert.equal(configureWebToolCapabilities(yaml,doc),0);
    assert.deepEqual(doc.toJS(),expected);
    continue;
  }
  assert.equal(nativeFileTools.length,1);
  nativeFileTools[0].config={...nativeFileTools[0].config,applyPatch:false};
  const preset=expected[0].insert[0];
  if(preset.config.id==='ptc')preset.disabled=true;
  disableUnavailable(preset.config.plugins);
  assert.equal(configureWebToolCapabilities(yaml,doc),1);
  const out=String(doc);
  assert.deepEqual(parse(out).toJS(),expected);
  const names=[];
  const ctx={fs:{}, get:()=>undefined, tools:{register:tool=>names.push(tool.name)},
    inject(services,callback){if(services.includes('attachments'))callback(ctx);}};
  fsPlugin.apply(ctx,fsPlugin.Config(nativeFileTools[0].config));
  const editable=expected[0].insert[0].config.id!=='minimal';
  assert.equal(names.includes('apply_patch'),false);
  assert.equal(names.includes('write'),editable);
  assert.equal(names.includes('edit'),editable);
  assert.ok(names.includes('read_image'));
  const destination=process.argv[3]?path.join(process.argv[3],path.basename(file)):file;
  await writeFile(destination,out);
}

const registryFile=installed.resolve('@deepseek-ai/dsh-agent-preset-registry/package.json');
const registry=JSON.parse(await readFile(registryFile,'utf8'));
assert.equal(registry.version,'0.3.0-rc.3');
assert.equal(registry.main,'lib/index.js');
assert.equal(registry.exports['.'].default,'./lib/index.js');
registry.main='lib/maimi-web.js';
registry.exports['.'].default='./lib/maimi-web.js';
const registryTarget=process.argv[3] ?? path.dirname(registryFile);
const moduleTarget=process.argv[3] ?? path.join(path.dirname(registryFile),'lib');
await copyFile(new URL('./web-preset-registry.mjs',import.meta.url),path.join(moduleTarget,'maimi-web.js'));
await writeFile(path.join(registryTarget,'package.json'),JSON.stringify(registry,null,2)+'\n');
