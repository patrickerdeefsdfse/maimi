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

async function setup(t,{corrupt=false,fast=false,delay=()=>0,invalidProbe=false}={}) {
  const folder=fs.mkdtempSync(path.join(fs.realpathSync.native(tmpdir()),'maimi-index-'));
  t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  const root=path.join(folder,'dsh'),target=path.join(root,'node_modules','demo');
  fs.mkdirSync(target,{recursive:true});
  const paths=['a.mjs','b.mjs','c.cjs','updated.mjs','late.mjs'];
  const records=["export {value} from './b.mjs';","export const value=7;","module.exports=8;","export default 0;","export default 4;"];
  for(let i=0;i<70;i++){
    paths.push('sample'+i+'.mjs');
    records.push('export default '+i+';');
  }
  for(const unit of ['dsh-error','dsh-brand','dsh-lazy-require','dsh-session-search']){
    const lib=path.join(root,'node_modules','@deepseek-ai',unit,'lib');
    fs.mkdirSync(lib,{recursive:true});
    fs.writeFileSync(path.join(lib,'index.js'),invalidProbe?' '.repeat(4097):'');
  }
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
    .replace('hooks.deregister();','removals++; hooks.deregister();')
    + '\nexport let removals=0;\nlet clock=0;\nexport function advance(ms){clock+=ms;}\n'
    + 'const performance={now:()=>clock+='+ (fast?0:3) +'};\n';
  const entry=path.join(maimi,'startup-source.mjs');
  fs.writeFileSync(entry,fixture);
  const seen=[];
  const prefix=pathToFileURL(target+path.sep).href;
  const loader=await import(pathToFileURL(entry));
  const observer=registerHooks({load(url,context,next){
    if(url.startsWith(prefix)){
      const name=url.slice(prefix.length);
      seen.push(name);
      loader.advance(delay(name));
    }
    return next(url,context);
  }});
  t.after(()=>observer.deregister());
  const done=loader.useStartupSources(root);
  t.after(done);
  return {target,prefix,pack,loader,load:name=>import(new URL(name,prefix)),seen,done};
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

test('warm probes can switch once after four slow reads, preserving later hooks and module identity',async t=>{
  const {load,done,prefix,target,loader,seen}=await setup(t,{fast:true,delay:name=>name==='sample1.mjs'?0:2});
  const outerLoads=[],resolved=[];
  const outer=registerHooks({
    resolve(specifier,context,next){
      const result=next(specifier,context);
      if(result.url.startsWith(prefix))resolved.push(result.url.slice(prefix.length));
      return result;
    },
    load(url,context,next){
      if(url.startsWith(prefix))outerLoads.push(url.slice(prefix.length));
      return next(url,context);
    },
  });
  t.after(()=>outer.deregister());
  const first=['sample0.mjs','sample1.mjs','b.mjs?other.js','sample2.mjs','sample3.mjs','sample4.mjs'];
  for(const name of first)await load(name);
  const a=await load('a.mjs');
  assert.equal(a.value,7);
  assert.equal(a,await load('a.mjs'));
  assert.equal(createRequire(import.meta.url)(path.join(target,'c.cjs')),8);
  assert.deepEqual(seen,first);
  assert.deepEqual(outerLoads,[...first,'a.mjs','b.mjs','c.cjs']);
  assert.ok(resolved.includes('b.mjs'));
  fs.writeFileSync(path.join(target,'updated.mjs'),'export default 999;');
  assert.equal((await load('updated.mjs')).default,999);
  done();
  done();
  assert.equal(loader.removals,1);
  assert.equal((await load('late.mjs')).default,4);
  assert.deepEqual(seen,[...first,'updated.mjs','late.mjs']);
  assert.equal(outerLoads.at(-1),'late.mjs');
});

test('warm sampling disarms after 64 reads with only three slow ones',async t=>{
  const {load,loader,seen,done,prefix}=await setup(t,{fast:true,delay:name=>Number(name.match(/\d+/)[0])>=61?3:1.99});
  let count=0;
  const later=registerHooks({load(url,context,next){
    if(url.startsWith(prefix))count++;
    return next(url,context);
  }});
  t.after(()=>later.deregister());
  for(let i=0;i<70;i++){
    assert.equal((await load('sample'+i+'.mjs')).default,i);
    assert.equal(loader.removals,i<63?0:1);
  }
  done();
  assert.equal(loader.removals,1);
  assert.equal(seen.length,70);
  assert.equal(count,70);
});

test('sampling does not swallow load errors or reactivate after release inside an earlier hook',async t=>{
  const marker=new Error('synthetic load failure');
  const {load,loader,seen,done}=await setup(t,{fast:true,delay:name=>{
    if(name==='sample0.mjs')throw marker;
    if(name==='sample4.mjs')done();
    return 3;
  }});
  await assert.rejects(load('sample0.mjs'),error=>error===marker);
  for(let i=1;i<=5;i++)assert.equal((await load('sample'+i+'.mjs')).default,i);
  assert.equal(loader.removals,1);
  assert.equal(seen.length,6);
});

for(const state of ['corrupt','removed','invalidProbe','cancel']){
  test('warm fallback leaves Node in control on '+state,async t=>{
    const {load,loader,pack,seen,done}=await setup(t,{fast:true,delay:()=>3,[state]:true});
    for(let i=0;i<3;i++)await load('sample'+i+'.mjs');
    if(state==='removed')fs.unlinkSync(pack);
    if(state==='cancel')done();
    await load('sample3.mjs');
    assert.equal(loader.removals,state==='invalidProbe'?0:1);
    assert.equal((await load('a.mjs')).value,7);
    assert.deepEqual(seen,['sample0.mjs','sample1.mjs','sample2.mjs','sample3.mjs','a.mjs','b.mjs']);
  });
}
