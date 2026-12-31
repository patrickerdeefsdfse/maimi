import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {mkdtemp, readFile, readdir, rm} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {pathToFileURL} from 'node:url';

const runtime=process.env.MAIMI_TEST_DSH_ROOT;
const primary=process.env.MAIMI_TEST_PRIMARY_RUNTIME;
const windows={skip:process.platform!=='win32'||!runtime||!primary};

async function fixture(t) {
  const req=createRequire(join(runtime,'package.json'));
  const load=name=>import(pathToFileURL(req.resolve('@deepseek-ai/'+name)));
  const {Context}=await load('cordis');
  const root=await mkdtemp(join(tmpdir(),'maimi-table-'));
  const ctx=new Context();
  t.after(async()=>{
    try { await ctx.fiber.dispose(); }
    finally { await rm(root,{recursive:true,force:true}); }
  });
  const outputDirectory=join(root,'outputs');
  await ctx.plugin((await load('dsh-office-kit')).default,{outputDirectory}).await();
  return {root,outputDirectory,kit:ctx.get('officeKit')};
}

function request(key,bytes) {
  return {extension:'docx',format:'txt',output:{owner:'synthetic',name:'内容.txt'},
    source:{key,version:'1',bytes:bytes.length,read:async()=>({bytes,version:'1'})}};
}

test('native DOCX text export keeps paragraphs and tabular order without exposing intermediate files', windows, async t=>{
  const {root,outputDirectory,kit}=await fixture(t);
  execFileSync(join(primary,'dependencies','python','python.exe'),['-I','-B','-X','utf8','-c',[
    'from docx import Document',
    'd=Document()',
    'd.add_paragraph("第一段 START")',
    'd.save("plain.docx")',
    't=d.add_table(2,2)',
    't.cell(0,0).text="Apple"',
    't.cell(0,1).text="7"',
    't.cell(1,0).text="橙子"',
    't.cell(1,1).text="4"',
    'd.add_paragraph("中间段")',
    'd.add_table(1,1).cell(0,0).text="Total 11"',
    'd.add_paragraph("最后一段 END")',
    'd.save("中文 表格.docx")',
  ].join('\n')],{cwd:root,windowsHide:true,timeout:30000});
  for (const name of ['plain.docx','中文 表格.docx']) {
    const path=join(root,name);
    const original=await readFile(path);
    const result=await kit.convertTo(request(path,original),AbortSignal.timeout(45000));
    const lines=(await readFile(result.path,'utf8')).trim().split(/[\r\n]+/u).filter(Boolean);
    assert.deepEqual(lines,name==='plain.docx'?['第一段 START']:
      ['第一段 START','Apple\t7','橙子\t4','中间段','Total 11','最后一段 END']);
    assert.deepEqual(await readFile(path),original);
  }
  assert.equal((await readdir(outputDirectory,{recursive:true})).some(f=>/\.odt$/i.test(f)),false);
});

test('native DOCX text export preserves cancellation, read refusals and invalid input errors', windows, async t=>{
  const {kit}=await fixture(t);
  const invalid=request('invalid',Buffer.from('not a document'));
  await assert.rejects(kit.convertTo(invalid,AbortSignal.timeout(30000)),{code:'invalid-document'});
  const denied=request('denied',Buffer.from('denied'));
  let reads=0;
  denied.source.read=async()=>{reads++;throw Error('fixture refused');};
  await assert.rejects(kit.convertTo(denied,AbortSignal.abort()));
  assert.equal(reads,0);
  await assert.rejects(kit.convertTo(denied,AbortSignal.timeout(30000)));
  assert.equal(reads,1);
});
