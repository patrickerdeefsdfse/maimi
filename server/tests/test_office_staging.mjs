import {strict as assert} from 'node:assert';
import {test} from 'node:test';
import {mkdtemp,mkdir,readFile,readdir,realpath,rm,writeFile,utimes} from 'node:fs/promises';
import {basename,dirname,join} from 'node:path';
import {tmpdir} from 'node:os';
import {saveConverted,prune,reserve} from '../worker/personal-cloud/office-kit-executor.mjs';
import {retainToolEnvironment} from '../worker/personal-cloud/execution-rpc-core.mjs';

async function setup(t){
 const root=await realpath(await mkdtemp(join(tmpdir(),'maimi-office-')));
 t.after(()=>rm(root,{recursive:true,force:true}));
 const path=join(root,'source.txt');
 await writeFile(path,'fixture');
 const signal=new AbortController().signal;
 return {root,signal,save:(name,now,override=signal)=>saveConverted(root,name,{path,bytes:7},override,now)};
}

test('separate retained filenames share a bounded directory and keep the preview slot',async t=>{
 const {root,save}=await setup(t);
 const names=new Set();
 for(let i=0;i<12;++i){
  const name=i+'.pdf';
  const result=await save(name);
  assert.equal(basename(result.path),name);
  names.add(dirname(result.path));
  assert.equal(await readFile(result.path,'utf8'),'fixture');
 }
 assert.equal(names.size,1);
 assert.equal(basename(await reserve(root)),'out-0');
});

test('same-name versions do not replace a delivered file',async t=>{
 const {root,save}=await setup(t);
 const paths=new Set();
 for(let i=0;i<7;++i)paths.add((await save('same.xlsx')).path);
 assert.equal(paths.size,7);
 await assert.rejects(save('same.xlsx'),{code:'busy'});
 assert.equal(basename(await reserve(root)),'out-0');
 for(const path of paths)assert.equal(await readFile(path,'utf8'),'fixture');
});

test('expired known copy can be retired, a changed copy remains',async t=>{
 const {root,save}=await setup(t);
 const old=Date.now()-7200000;
 const changed=await save('changed.docx',old);
 await writeFile(changed.path,'updated');
 const stale=await save('stale.docx',old);
 await utimes(join(dirname(stale.path),'maimi-office-kit-retained-v1'),new Date(old),new Date(old));
 await prune(root);
 assert.equal(await readFile(changed.path,'utf8'),'updated');
 await assert.rejects(readFile(stale.path),{code:'ENOENT'});
});

test('aborted publication creates no output and respects an existing lock',async t=>{
 const {root,save}=await setup(t);
 const stop=new AbortController();
 stop.abort();
 await assert.rejects(save('report.pdf',undefined,stop.signal),{name:'AbortError'});
 await mkdir(join(root,'.publishing'));
 await assert.rejects(save('report.pdf'),{code:'busy'});
 assert.deepEqual((await readdir(root)).sort(),['.publishing','source.txt']);
});

test('a tool inherits only its required runtime environment',()=>{
 const env={PATH:'/usr/bin',HOME:'/tmp',LANG:'C.UTF-8',CLOUD_POD_UID:'fixture',
  MAIMI_TEMPORARY_TURN:'1',CLOUD_ROUTE_TOKEN:'fixture',OTHER_SETTING:'fixture'};
 retainToolEnvironment(env);
 assert.deepEqual(env,{PATH:'/usr/bin',HOME:'/tmp',LANG:'C.UTF-8'});
});
