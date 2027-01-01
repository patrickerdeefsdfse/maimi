import assert from 'node:assert/strict';
import {test} from 'node:test';
import fs from 'node:fs';
import path from 'node:path';
import {tmpdir} from 'node:os';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {gzipSync} from 'node:zlib';
import {registerHooks,createRequire} from 'node:module';
import {useStartupSources} from '../shell/maimi/startup-source.mjs';

const source = new URL('../shell/maimi/startup-source.mjs', import.meta.url);
const digest = bytes=>createHash('sha256').update(bytes).digest('hex');
test('production source pack is version pinned and excludes personal plugins and metadata',()=>{
  const rows = JSON.parse(fs.readFileSync(new URL('./fixtures/startup-sources.json',import.meta.url)));
  assert.equal(rows.length,1604);
  assert.equal(new Set(rows.map(s=>s.toLowerCase())).size,rows.length);
  for (const name of rows) assert.match(name,/^(?:@?[\w-][\w.-]*\/)+[\w-][\w.-]*\.[mc]?js$/);
  const build = fs.readFileSync(new URL('./fixtures/build-startup-index.mjs',import.meta.url),'utf8');
  const pin = fs.readFileSync(source,'utf8').match(/const expected = '([a-f0-9]{64})'/)[1];
  assert.ok(build.includes(pin));
  assert.doesNotThrow(useStartupSources('custom-runtime'));
});

async function setup(t,{corrupt=false,fast=false}={}) {
  const folder=fs.mkdtempSync(path.join(fs.realpathSync.native(tmpdir()),'maimi-index-'));
  t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const root=path.join(folder,'dsh'),target=path.join(root,'node_modules','demo');
  fs.mkdirSync(target,{recursive:true});
  const paths=['a.mjs','b.mjs','c.cjs','updated.mjs','late.mjs'];
  const records=["export {value} from './b.mjs';","export const value=7;","module.exports=8;","export default 0;","export default 4;"];
  const table=paths.map((p,i)=>['demo/'+p,records[i].length]);
  const plain=Buffer.from(JSON.stringify(table)+'\n'+records.join(''));
  for (const [i,p] of paths.entries()) fs.writeFileSync(path.join(target,p),records[i]);
  const maimi=path.join(folder,'maimi');
  fs.mkdirSync(maimi);
  const pack=path.join(maimi,'host-assets.bin');
  fs.writeFileSync(pack,gzipSync(corrupt?Buffer.alloc(plain.length):plain));
  // Test synthetic source bytes by pinning this disposable copy only. The
  // distributed module has no override, environment variable or debug switch.
  const fixture=fs.readFileSync(source,'utf8')
    .replace(/const expected = '.*';/,'const expected = '+JSON.stringify(digest(plain))+';')
    .replace('22_462_552',String(plain.length)).replace('!== 1604','!== '+table.length)
    .replace("process.platform !== 'win32'","false").replace("process.versions.node !== '24.22.3'","false")
    .replace('!coldStorage(base)',String(fast));
  const entry=path.join(maimi,'startup-source.mjs');
  fs.writeFileSync(entry,fixture);
  const seen=[];
  const prefix=pathToFileURL(target+path.sep).href;
  const observer=registerHooks({load(url,context,next){
    if(url.startsWith(prefix))seen.push(url.slice(prefix.length));
    return next(url,context);
  }});
  t.after(()=>observer.deregister());
  const stop=(await import(pathToFileURL(entry))).useStartupSources(root);
  let active=true;
  const done=()=>{if(active)stop();active=false;};
  t.after(done);
  return {target,load:name=>import(new URL(name,prefix)),seen,done};
}

test('loader preserves ESM, CommonJS, replacements and releases before late imports',async t=>{
  const {target,load,seen,done}=await setup(t);
  assert.equal((await load('a.mjs')).value,7);
  assert.equal(createRequire(import.meta.url)(path.join(target,'c.cjs')),8);
  assert.deepEqual(seen,[]);
  const f=path.join(target,'updated.mjs');
  fs.writeFileSync(f,'export default 9;');
  const later=new Date(Date.now()+10000);
  fs.utimesSync(f,later,later);
  assert.equal((await load('updated.mjs')).default,9);
  assert.equal((await load('b.mjs?plugin')).value,7);
  await assert.rejects(load('unavailable.mjs'),{code:'ERR_MODULE_NOT_FOUND'});
  done();
  assert.equal((await load('late.mjs')).default,4);
  assert.deepEqual(seen,['updated.mjs','b.mjs?plugin','late.mjs']);
});

for(const state of ['fast','corrupt']){
  test(state+' path leaves normal module reads untouched',async t=>{
    const {load,seen}=await setup(t,{[state]:true});
    assert.equal((await load('a.mjs')).value,7);
    assert.deepEqual(seen,['a.mjs','b.mjs']);
  });
}
