// Point MAIMI_PATCHED_CHAT_ROOT at the assembled chat worker's DSH root.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {createRequire} from 'node:module';
import {basename, join} from 'node:path';
import {pathToFileURL} from 'node:url';

const runtime=process.env.MAIMI_PATCHED_CHAT_ROOT;
const options={skip:runtime?false:'requires a staged chat worker'};
const digest=data=>createHash('sha256').update(data).digest('hex');
async function fixture(t){
 const require=createRequire(join(runtime,'package.json'));
 const {LocalAttachmentStore}=await import(pathToFileURL(require.resolve('@deepseek-ai/dsh-attachment-local')));
 const dir=await mkdtemp(join(tmpdir(),'maimi-leaves-'));
 t.after(()=>rm(dir,{recursive:true,force:true}));
 const store={root:join(dir,'attachments','v1')};
 const api=LocalAttachmentStore.prototype;
 const body=Buffer.from('MAIMI-LEAF-SYNTHETIC');
 async function roundtrip(name){
  const ref=await api.saveFileStream.call(store,{name,data:[body]});
  assert.equal(ref.attachmentId,'sha256:'+digest(body));
  assert.equal(ref.name,basename(api.fileHostPath.call(store,ref)));
  assert.ok(Buffer.byteLength(ref.name)<=255);
  assert.doesNotMatch(ref.name,/[\uFFFD/\\]/u);
  const chunks=[];
  for await(const chunk of api.readFileStream.call(store,ref))chunks.push(chunk);
  assert.deepEqual(Buffer.concat(chunks),body);
  return ref.name;
 }
 return roundtrip;
}

test('long upload leaves preserve extensions and disambiguate identical prefixes',options,async t=>{
 const roundtrip=await fixture(t);
 const stem='测试 📎'.repeat(30);
 for(const ext of ['.xlsX','.pptx','.docx','.PDF','.txt','.zip']){
  const name=stem+'A'+ext;
  const a=await roundtrip(name);
  assert.ok(a.endsWith('~'+digest(name).slice(0,12)+ext));
  assert.equal(await roundtrip('C:\\fixture\\'+name),a);
  assert.equal(await roundtrip(a),a);
  assert.notEqual(await roundtrip(stem+'B'+ext),a);
 }
});

test('prior legal leaves retain their exact identity, including truncated 255-byte names',options,async t=>{
 const roundtrip=await fixture(t);
 for(const name of ['archive.tar.gz','旧'.repeat(85),'a'.repeat(251)+'.pdf','数据 01.xlsx']){
  assert.equal(await roundtrip(name),name);
 }
 assert.equal(await roundtrip('../fixture/CON.pdf'),'_CON.pdf');
 assert.equal(await roundtrip('x?.txt'),'x_.txt');
});
