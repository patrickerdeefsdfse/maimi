import assert from 'node:assert/strict';
import {test} from 'node:test';
import {mkdtemp,readFile,realpath,rm,writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {EventEmitter} from 'node:events';
import {PassThrough} from 'node:stream';
import {pathToFileURL} from 'node:url';
import {execFileSync} from 'node:child_process';
import * as skill from '../shell/maimi/wps-read/skill.mjs';
import {checkOrdinaryReader,ordinaryTool,pythonIn} from '../shell/maimi/wps-read/ordinary-reader.mjs';
import {runReader} from '../shell/maimi/wps-read/read-wps.mjs';

const runtimeRoot=process.env.MAIMI_TEST_DSH_ROOT;
const primaryRuntime=process.env.MAIMI_TEST_PRIMARY_RUNTIME;
const synthetic='C:\\test\\摘 要.xlsx';
const signal=AbortSignal.timeout(90_000);
const direct=ordinaryTool('fixture',def=>def);

function setup({refuse,changed,denyProcess,denySandbox,noOutput,shortRead,changedDuringParse}={}) {
  const calls=[];
  const services={
    workingDirectory:{ensure:()=> 'C:\\test'},
    fs:{
      resolve:async name=>name, processPath:target=>target,
      stat:async()=>({type:'file',size:shortRead?8:6,version:
        (changed&&calls.length)||(changedDuringParse&&calls.includes('spawn'))?'b':'a'}),
      readBytes:async()=>{calls.push('read');if(refuse)throw Object.assign(Error('private path'),{code:'EACCES'});return Buffer.from('sample');},
    },
    sandboxPolicy:{resolve:({session,mode})=>({sessionId:session.id,mode,workspaceRoot:'C:\\test'})},
    sandbox:{confine:async(argv,policy)=>{
      calls.push('confine');
      assert.equal(policy.mode,'read-only');
      assert.equal(policy.sessionId,'child');
      if(denySandbox)throw Object.assign(Error('private path'),{code:'SANDBOX_DENIED'});
      return {argv:['fixture-runner',...argv],enforcement:'full'};
    }},
    subprocess:{spawn:({argv,stdio})=>{
      calls.push('spawn');
      assert.equal(argv[0],'fixture-runner');
      assert.ok(!argv.includes(synthetic));
      assert.ok(!argv.includes('sample'));
      assert.equal(Buffer.from(stdio.stdin.data,'base64').toString(),'sample');
      assert.equal(stdio.stdout.spill,undefined);
      if(denyProcess)throw Object.assign(Error('private path'),{code:'EPERM'});
      const text=noOutput?'':JSON.stringify({schema:'maimi-ordinary-read/v1',status:'READ',format:'xlsx',text:'ok',plaintext_files_created:0});
      return {done:Promise.resolve({exitCode:0}),collected:{stdout:{readFrom:()=>({text,lossy:false})}},
        terminate(){},waitForExit:async()=>true};
    }},
  };
  const agent={session:{id:'child'},ctx:{get:name=>services[name]}};
  return {calls,run:(args={})=>direct.execute({file_path:synthetic,...args},{agent,signal})};
}
test('session providers, fixed arguments, bounded in-memory exchange',async()=>{
  const {calls,run}=setup();
  assert.equal(JSON.parse(await run()).text,'ok');
  assert.deepEqual(calls,['read','confine','spawn']);
});
test('no launch on missing agent, network path, invalid range, denied read or stale source',async()=>{
  await assert.rejects(direct.execute({file_path:synthetic},{signal}),/未获许可/);
  const {calls,run}=setup();
  for (const file_path of ['\\\\host\\file.docx','C:\\sample.pdf:alternate.pdf','C:\\temp\\..\\data.pdf','C:\\doc.docm']){
    await assert.rejects(run({file_path}),/FILE_REQUIRED/);
  }
  await assert.rejects(run({count:1000}),/FILE_REQUIRED/);
  assert.deepEqual(calls,[]);
  for (const option of ['refuse','changed','denySandbox']){
    const t=setup({[option]:true});
    await assert.rejects(t.run(),/REFUSED|FILE_CHANGED/);
    assert.ok(!t.calls.includes('spawn'));
  }
});
test('refusal and no output are terminal states, not retried',async()=>{
  for(const key of ['denyProcess','noOutput']){
    const {calls,run}=setup({[key]:true});
    await assert.rejects(run(),err=>/REFUSED|NO_OUTPUT/.test(err.message)&&!err.message.includes('private'));
    assert.deepEqual(calls,['read','confine','spawn']);
  }
});
test('partial reads never reach the parser and a stale parse is never returned',async()=>{
  const partial=setup({shortRead:true});
  await assert.rejects(partial.run(),/FILE_CHANGED/);
  assert.deepEqual(partial.calls,['read']);
  const edited=setup({changedDuringParse:true});
  await assert.rejects(edited.run(),/FILE_CHANGED/);
  assert.deepEqual(edited.calls,['read','confine','spawn']);
});
test('native self-check requires the registered tool, not only the skill',async()=>{
  const probe=await checkOrdinaryReader({get:()=>({get:()=>undefined})},'C:\\fixture');
  assert.equal(probe.error,'READER_UNAVAILABLE');
});

test('WPS launch rejection, missing output and empty READ cannot report success', async()=>{
  const request={file:synthetic,timeoutMs:1000,maxChars:100};
  for(const [mode,expected] of [['sync','WPS_ACCESS_DENIED'],['async','WPS_ACCESS_DENIED'],
    ['blank','HELPER_NO_OUTPUT'],['empty','NO_TEXT_IN_RANGE']]){
    let calls=0;
    const result=await runReader(request,{platform:'win32',script:'test',spawnProcess:()=>{
      calls++;
      const error=Object.assign(Error('private path'),{code:'EPERM'});
      if(mode==='sync')throw error;
      const child=Object.assign(new EventEmitter(),{stdin:new PassThrough(),stdout:new PassThrough(),stderr:new PassThrough()});
      queueMicrotask(()=>{
        if(mode==='async')child.emit('error',error);
        if(mode==='empty')child.stdout.write(JSON.stringify({schema:'maimi-wps-read/v1',status:'READ',text:'',cleanup_confirmed:true}));
        child.emit('close',0);
      });
      return child;
    }});
    assert.equal(result.error,expected);
    assert.equal(result.status,expected==='WPS_ACCESS_DENIED'?'REFUSED':'FAILED');
    assert.equal(calls,1);
    assert.ok(!JSON.stringify(result).includes('private path'));
  }
});

test('Windows DSH native registration, read-only runner and synthetic file reads', {
  skip:process.platform!=='win32'||!runtimeRoot||!primaryRuntime,timeout:90_000,
},async()=>{
  // Windows TEMP may use an 8.3 alias. Supply the canonical selection that
  // DSH will verify, without relaxing the reader's path identity check.
  const root=await mkdtemp(join(await realpath(process.env.MAIMI_READER_TEST_DIR||tmpdir()),'maimi-docs-'));
  const req=createRequire(join(runtimeRoot,'package.json'));
  const load=p=>import(pathToFileURL(req.resolve('@deepseek-ai/'+p)));
  const {Context}=await load('cordis');
  const {SkillRegistry}=await load('dsh-skill');
  const ctx=new Context();
  try {
    for (const plugin of [SkillRegistry,(await load('dsh-session-data-persisted')).default,(await load('dsh-session-projection')).default,
      (await load('dsh-system-prompt')).default,(await load('dsh-tools')).default, await load('dsh-tool-registry-native'),
      (await load('dsh-fs-local')).default,(await load('dsh-subprocess-local')).default,(await load('dsh-sandbox-local')).default,
      (await load('dsh-sandbox-policy')).default]) await ctx.plugin(plugin).await();
    await ctx.plugin(skill,{runtimeRoot,primaryRuntime,node:process.execPath,root}).await();
    assert.equal((await ctx.skills.get('wps-read')).provider,'maimi-wps');
    const agent={session:{id:'fixture',header:{cwd:root}},ctx:{get:key=>
      key==='workingDirectory'?{ensure:async()=>root}:ctx.get(key)}};
    const tool=ctx.tools.get('maimi_read_document',agent);
    assert.equal(tool?.name,'maimi_read_document');
    assert.deepEqual(await checkOrdinaryReader(ctx,primaryRuntime),{formats:{docx:true,xlsx:true,pdf:true}});
    execFileSync(pythonIn(primaryRuntime),['-I','-B','-X','utf8','-c',String.raw`
from docx import Document
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
data = "MANUAL-READ-2026 Apple 7 Orange 4 Total 11"
doc = Document()
doc.add_paragraph(data)
doc.add_table(1,1).cell(0,0).text = "末行"
from docx.oxml import OxmlElement
hidden = doc.add_paragraph().add_run("OUT-OF-VIEW")
hidden._r.get_or_add_rPr().append(OxmlElement("w:webHidden"))
doc.save("文 档.docx")
wb = Workbook()
wb.active.append(["MANUAL-READ-2026", "Apple 7", "Orange 4", "Total 11"])
wb.active.append(["末行"])
wb.save("文 档.xlsx")
from zipfile import ZipFile
with ZipFile("文 档.xlsx") as src, ZipFile("短范围.xlsx", "w") as dest:
    for item in src.infolist():
        raw = src.read(item)
        if item.filename == "xl/worksheets/sheet1.xml":
            assert b'A1:D2' in raw
            raw = raw.replace(b'A1:D2', b'A1:A1')
        dest.writestr(item, raw)
wb.active.protection.sheet = True
wb.save("保护.xlsx")
writer = PdfWriter()
page = writer.add_blank_page(width=500,height=200)
font = DictionaryObject({NameObject("/Type"):NameObject("/Font"), NameObject("/Subtype"):NameObject("/Type1"),NameObject("/BaseFont"):NameObject("/Helvetica")})
page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/Fx"):font})})
stream = DecodedStreamObject()
stream.set_data(("BT /Fx 12 Tf 10 50 Td ("+data+") Tj ET").encode())
page[NameObject("/Contents")] = writer._add_object(stream)
writer.write("文 档.pdf")
`],{cwd:root,windowsHide:true,timeout:25_000});
    const invoke=(file,opts={})=>tool.execute({file_path:join(root,file),...opts},{agent,signal});
    for (const ext of ['docx','xlsx','pdf']){
      const file='文 档.'+ext;
      const before=await readFile(join(root,file));
      const result=JSON.parse(await invoke(file));
      assert.equal(result.status,'READ');
      assert.match(result.text,/MANUAL-READ-2026\s+Apple 7\s+Orange 4\s+Total 11/);
      if(ext!=='pdf')assert.match(result.text,/末行/);
      assert.doesNotMatch(result.text,/OUT-OF-VIEW/);
      assert.deepEqual(await readFile(join(root,file)),before);
    }
    assert.equal(JSON.parse(await invoke('文 档.xlsx',{start:2,count:1})).text,'末行');
    assert.equal(JSON.parse(await invoke('短范围.xlsx',{start:2,count:1})).text,'末行');
    const first=JSON.parse(await invoke('短范围.xlsx',{columns:1}));
    assert.equal(first.truncated,true);
    assert.doesNotMatch(first.text,/Apple/);
    await assert.rejects(invoke('保护.xlsx'),/PROTECTED_OR_UNRECOGNIZED/);
    await writeFile(join(root,'unknown.docx'),'not an ordinary document');
    await assert.rejects(invoke('unknown.docx'),/PROTECTED_OR_UNRECOGNIZED/);
  } finally {
    await ctx.fiber.dispose();
    if(!process.env.MAIMI_READER_TEST_DIR) await rm(root,{recursive:true,force:true});
  }
});
