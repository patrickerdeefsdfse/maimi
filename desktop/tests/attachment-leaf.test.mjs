import assert from 'node:assert/strict';
import {mkdtemp, rm} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {pathToFileURL} from 'node:url';

const runtime=process.env.MAIMI_TEST_DSH_ROOT;
test('long attachment leaves retain the real suffix and distinct references without altering bytes',
  {skip: !runtime}, async t=>{
    const req=createRequire(join(runtime,'package.json'));
    const load=key=>import(pathToFileURL(req.resolve('@deepseek-ai/'+key)));
    const {Context}=await load('cordis');
    const override=process.env.MAIMI_TEST_ATTACHMENT_PLUGIN;
    const provider=override?await import(pathToFileURL(override)):await load('dsh-attachment-local');
    const root=await mkdtemp(join(tmpdir(),'maimi-leaf-'));
    const ctx=new Context();
    t.after(async()=>{
      try { await ctx.fiber.dispose(); }
      finally { await rm(root,{recursive:true,force:true}); }
    });
    await ctx.plugin((await load('dsh-fs-local')).default,{cwd:root}).await();
    await ctx.plugin(provider.default,{dshHome:root}).await();
    const attachments=ctx.get('attachments');
    const data=Buffer.from('synthetic');
    const signal=AbortSignal.timeout(20000);
    async function store(name) {
      const ref=await attachments.saveFile({name,data,mediaType:'application/octet-stream'});
      assert.ok(Buffer.byteLength(ref.name)<=255);
      if(process.platform==='win32')assert.ok(attachments.fileHostPath(ref).length<=259);
      assert.doesNotMatch(ref.name,/[/\\\u0000-\u001f\ufffd]/u);
      const actual=Buffer.concat(await Array.fromAsync(attachments.readFileStream(ref,signal)));
      assert.deepEqual(actual,data);
      return ref.name;
    }
    const long='中文 长名📎'.repeat(24);
    const first=await store(long+'甲.XLSX');
    assert.match(first,/~[0-9a-f]{12}\.XLSX$/u);
    assert.equal(await store('C:\\test\\'+long+'甲.XLSX'),first);
    assert.equal(await store(first),first);
    assert.notEqual(await store(long+'乙.XLSX'),first);
    assert.match(await store(long+'.pdf.exe'),/\.exe$/);
    assert.doesNotMatch(await store(long+'.data_extension_untrusted'),/\.data_extension_untrusted$/);
    for(const ext of ['pdf','pptx','docx','xlsx','txt','csv','7z']) {
      assert.ok((await store(long+'.'+ext)).endsWith('.'+ext));
    }
    assert.equal(await store('会议 记录.docx'),'会议 记录.docx');
    const prior=await attachments.saveFile({name:'prior.txt',data});
    for(const legal of ['中'.repeat(85),'中'.repeat(83)+'a.xlsx','a'.repeat(251)+'.pdf']){
      const priorPath=attachments.fileHostPath({...prior,name:legal});
      const name=await store(legal);
      if(process.platform==='win32'&&priorPath.length>259)assert.notEqual(name,legal);
      else assert.equal(name,legal);
      // Even after a new name was shortened, historical references remain readable.
      assert.ok(priorPath.endsWith(legal));
    }
    const streamName='file'.repeat(60)+'.docx';
    const streamed=await attachments.saveFileStream({name:streamName,data:[data]});
    assert.equal(streamed.name,await store(streamName));
    assert.equal(await store('C:\\tmp\\NUL.docx'), '_NUL.docx');
    assert.equal(await store('../../a:b?.txt'), 'a_b_.txt');
    assert.equal(await store('...'), 'file');
  });
