// Real DSH storage and host adapter, synthetic agents instead of employee sessions.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { mkdtemp, readFile, realpath, rm } from 'node:fs/promises';
import { createHash } from 'node:crypto';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';
import { matchesImageType, needsSaveDialog } from '../shell/src/image-download.ts';

const runtime=process.env.MAIMI_TEST_DSH_ROOT;
const windows={skip: !runtime || process.platform!=='win32'};
const sha=data=>createHash('sha256').update(data).digest('hex');
const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64');

async function fixture(t) {
  const root=await mkdtemp(join(await realpath(tmpdir()),'maimi-transfer-'));
  t.after(()=>rm(root,{recursive:true,force:true}));
  const req=createRequire(join(runtime,'package.json'));
  const load=key=>import(pathToFileURL(req.resolve('@deepseek-ai/'+key)));
  const {Context}=await load('cordis');
  const ctx=new Context();
  t.after(()=>ctx.fiber.dispose());
  await ctx.plugin((await load('dsh-fs-local')).default,{cwd:root}).await();
  await ctx.plugin((await load('dsh-attachment-local')).default,{dshHome:root}).await();
  return {ctx,root,load,signal:AbortSignal.timeout(20000)};
}

test('DSH upload receipts, same-name files, download hashes and image validation',windows,async t=>{
  const {ctx,load,signal}=await fixture(t);
  const {FileUploads}=await load('dsh-client-file-upload');
  const agents=new Map(['a','b'].map(id=>[id,{id,session:{id,header:{}}}]));
  const attachments=ctx.get('attachments');
  const upload=Object.create(FileUploads.prototype,{
    ctx:{value:{attachments,agents}},stagedFiles:{value:new WeakMap()},
    agentResolution:{value:{}},
  });
  const stream=bytes=>[bytes.subarray(0,5),bytes.subarray(5)];
  const receipts=[];
  for(const original of [Buffer.from('样例一'), Buffer.alloc(150000,33), Buffer.alloc(0)]) {
    const {receiptId,file}=await upload.uploadStream({
      sessionId:'a',name:'同 名.txt',signal,data:stream(original),
    });
    receipts.push(receiptId);
    assert.deepEqual(upload.resolve(agents.get('a'),receiptId).attachment,file);
    assert.equal(upload.resolve(agents.get('b'),receiptId),undefined);
    const bytes=Buffer.concat(await Array.fromAsync(attachments.readFileStream(file,signal)));
    assert.equal(sha(bytes),sha(original));
    assert.equal(file.attachmentId,'sha256:'+sha(original));
    assert.equal(file.name,'同 名.txt');
  }
  assert.equal(new Set(receipts).size,3);
  await assert.rejects(upload.uploadStream({sessionId:'a',data:stream(png),signal:AbortSignal.abort()}));
  const {image}=await upload.uploadImageStream({
    sessionId:'a',mediaType:'image/png',name:'图.png',signal,data:stream(png),
  });
  // DSH normalizes grayscale PNGs and can change the stored media type.
  const normalized=Buffer.from((await attachments.readImage(image,signal)).data);
  assert.ok(matchesImageType(normalized,image.mediaType));
  assert.equal(image.attachmentId,'sha256:'+sha(normalized));
  assert.equal(image.width,1);
  assert.equal(image.height,1);
  await assert.rejects(upload.uploadImageStream({
    sessionId:'b',mediaType:'image/png',signal,data:[Buffer.from('not an image')],
  }));
});

test('native drag resolves current local workspace only and preserves verified bytes',windows,async t=>{
  const {ctx,root,load,signal}=await fixture(t);
  const {sessionFileAddress}=await load('dsh-util-workspace-path');
  const {localDragResource}=await import(pathToFileURL(join(runtime,'../maimi/upstream-native/file-drag.mjs')));
  const fs=ctx.get('fs');
  const file=join(root,'合成 文件.txt');
  const target=await fs.resolve(file,{signal});
  const original=Buffer.alloc(180000,65);
  const created=await fs.writeBytes(target,original,{kind:'createIfAbsent'},signal);
  await assert.rejects(fs.writeBytes(target,png,{kind:'createIfAbsent'},signal));
  const session={id:'local',header:{cwd:root}};
  let host=null;
  const services={
    fs,sessions:new Map([[session.id,session]]),
    workingDirectory:{host:()=>host},
    sandboxPolicy:{resolve:()=>({workspaceRoot:root})},
  };
  const drag=(hostId)=>localDragResource({get:k=>services[k]},sessionFileAddress(session.id,file,hostId),signal);
  assert.deepEqual(await drag(),{path:file,size:original.length,sha256:sha(original)});
  assert.equal(await drag('remote'),null);
  host={id:'remote'};
  assert.equal(await drag(),null);
  host=null;
  await fs.writeBytes(target,Buffer.alloc(0),{kind:'replaceIfVersion',version:created.version},signal);
  assert.equal((await drag()).size,0);
  services.sessions.clear();
  assert.equal(await drag(),null);
  assert.equal((await readFile(file)).length,0);
});

test('downloads require confirmation for unexpected file names',()=>{
  for(const name of ['图.png','原稿.pdf','合成 数据.xlsx','报告.docx']) assert.equal(needsSaveDialog(name),false);
  for(const name of ['未知类型','目录/文件.txt','abc\u202edocx.png','报告.docx.exe']) assert.equal(needsSaveDialog(name),true);
  assert.equal(matchesImageType(png,'image/jpeg'),false);
});
