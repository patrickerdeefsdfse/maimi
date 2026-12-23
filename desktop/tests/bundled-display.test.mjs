import test from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {join} from 'node:path';
import {mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync, unlinkSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {pathToFileURL} from 'node:url';

const root=process.env.MAIMI_TEST_DSH_ROOT;
test('bundled display index is part of the sealed runtime', {skip:!root},()=>{
  const manifest=JSON.parse(readFileSync(join(root,'desktop-runtime.json')));
  const path='node_modules/@deepseek-ai/dsh-app-boot/lib/index.js';
  const entry=manifest.files.find(f=>f.path===path);
  const body=readFileSync(join(root,path));
  assert.equal(body.length,entry.bytes);
  assert.equal(createHash('sha256').update(body).digest('hex'),entry.sha256);
  assert.match(body.toString('utf8'),/function companyStaticLabels\(/);
});

test('display metadata follows active resolution and sees edits and removed resources', {skip:!root},async t=>{
  const {readPluginMeta}=await import(pathToFileURL(join(root,'node_modules/@deepseek-ai/dsh-app-boot/lib/index.js')));
  const name='@deepseek-ai/dsh-api-workspace-controller';
  const actual=readPluginMeta(name,pathToFileURL(join(root,'package.json')).href);
  assert.ok(actual?.title?.zh && !actual?.error,'run node --expose-internals for the native DSH resolver');
  const dir=mkdtempSync(join(tmpdir(),'display-labels-'));
  t.after(()=>rmSync(dir,{recursive:true,force:true}));
  const project=join(dir,'package.json'), pkg=join(dir,'node_modules',name);
  mkdirSync(join(pkg,'locale'),{recursive:true});
  writeFileSync(project,'{}');
  const metadata={name,version:'0.3.0-rc.4',description:'Personal fixture',
    exports:{'./package.json':'./package.json','./locale/*.json':'./locale/*.json'}};
  writeFileSync(join(pkg,'package.json'),JSON.stringify(metadata));
  const lang=join(pkg,'locale/en.json');
  const read=()=>readPluginMeta(name,pathToFileURL(project).href);
  assert.equal(read().description,metadata.description);
  for(const title of ['First','Changed']){
    writeFileSync(lang,JSON.stringify({meta:{title}}));
    assert.equal(read().title.en,title);
  }
  writeFileSync(lang,'invalid');
  assert.ok(read().error);
  unlinkSync(lang);
  const noFile=read();
  assert.ok(noFile.error || noFile.description===metadata.description);
  assert.deepEqual(readPluginMeta(name,pathToFileURL(join(root,'package.json')).href),actual);
});
