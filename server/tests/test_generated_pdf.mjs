import assert from 'node:assert/strict';
import test from 'node:test';
import {createHash,randomUUID} from 'node:crypto';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {mkdir,mkdtemp,readFile,rm,writeFile} from 'node:fs/promises';
import {ManagedOutputs} from '../worker/personal-cloud/managed-outputs-plugin.mjs';

// A single blank page with accurate byte offsets.
function blank(){
 let body='%PDF-1.7\n';
 const positions=[];
 for(const value of ['<< /Type /Catalog /Pages 2 0 R >>','<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
  '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 120 120] /Resources <<>> >>']){
  positions.push(body.length);
  body+=positions.length+' 0 obj\n'+value+'\nendobj\n';
 }
 const index=body.length;
 body+='xref\n0 4\n0000000000 65535 f \n';
 for(const pos of positions)body+=String(pos).padStart(10,'0')+' 00000 n \n';
 return body+'trailer\n<< /Size 4 /Root 1 0 R >>\nstartxref\n'+index+'\n%%EOF\n';
}

async function setup(t){
 const workspaceRoot=await mkdtemp(join(tmpdir(),'maimi-pdf-'));
 t.after(()=>rm(workspaceRoot,{recursive:true,force:true}));
 const id=randomUUID(),directory=join(workspaceRoot,'maimi-outputs',id+'-'+randomUUID());
 await mkdir(directory,{recursive:true});
 const sent=[];
 const service=new ManagedOutputs({workspaceRoot,transport:async(method,key,body)=>{
  assert.equal(key,id);
  if(method==='allocate')return {directory};
  assert.equal(method,'publish');
  sent.push(...body.files);
  return {published:body.files,retained:[]};
 }});
 await service.ensure(id);
 return {directory,sent,flush:()=>service.flush(id)};
}

test('incomplete PDF stays local, valid sibling publishes, corrected output can be saved once',async t=>{
 const {directory,sent,flush}=await setup(t);
 const target=join(directory,'新 报告.PDF');
 const good=blank(),cut=good.slice(0,-8);
 await writeFile(target,cut);await writeFile(join(directory,'note.txt'),'ok');
 const status=await flush();
 assert.equal(status.status,'attention');assert.equal(status.pending_files,1);
 assert.match(status.message,/PDF/);assert.deepEqual(sent.map(x=>x.name),['note.txt']);
 assert.equal(await readFile(target,'utf8'),cut);
 await writeFile(target,good);
 assert.equal((await flush()).status,'saved');
 assert.equal((await flush()).published_files,2);assert.equal(sent.length,2);
 assert.equal(sent[1].bytes,good.length);
 assert.equal(sent[1].sha256,createHash('sha256').update(good).digest('hex'));
});

test('reject empty, mislabeled, truncated, out of range or broken generated PDF index',async t=>{
 const {directory,sent,flush}=await setup(t);
 const data=blank();
 const samples=['','unrelated',data.replace('%PDF','ABCD'),data.slice(0,-10),
  ...['4','17','99999999999999999999'].map(n=>data.replace(/startxref\n\d+/,'startxref\n'+n))];
 for(const [i,s] of samples.entries())await writeFile(join(directory,i+'.pdf'),s);
 assert.equal((await flush()).pending_files,samples.length);assert.equal(sent.length,0);
});

test('accept the cross-reference stream envelope without interpreting binary content',async t=>{
 const {directory,sent,flush}=await setup(t);
 const prefix='%PDF-2.0\r\n%binary\r\n';
 const envelope=prefix+'7 0 obj<</Type/XRef/Length 1>>\nstream\nx\nendstream\nendobj\nstartxref\n'+prefix.length+'\n%%EOF';
 await writeFile(join(directory,'stream.pdf'),envelope);
 assert.equal((await flush()).status,'saved');assert.equal(sent.length,1);
});
