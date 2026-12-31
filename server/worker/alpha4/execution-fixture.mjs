// Exercise the exact executable and authenticated calls used by the execution manager.
// A caller with an already-running disposable host uses --existing and supplies its synthetic route token.
import assert from 'node:assert/strict';
import {randomBytes, randomUUID} from 'node:crypto';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {setTimeout as sleep} from 'node:timers/promises';

const existing=process.argv.includes('--existing');
const token=existing?process.env.CLOUD_ROUTE_TOKEN:randomBytes(32).toString('base64url');
const session=randomUUID();
const port=Number(process.env.MAIMI_EXECUTION_LISTEN_PORT||3084);
const base=`http://127.0.0.1:${port}`;
const headers={Authorization:`Bearer ${token}`,'Content-Type':'application/json'};
const child=existing?null:spawn(process.execPath,['/opt/personal-cloud/execution-agent.mjs'],{
  env:{...process.env,CLOUD_POD_UID:randomUUID(),CLOUD_WORKER_GENERATION:'1',CLOUD_ROUTE_TOKEN:token,
       CLOUD_OWNER_KEY:randomBytes(16).toString('hex')},stdio:['ignore','inherit','inherit']});

async function control(path){
  const reply=await fetch(base+path,{method:'POST',headers});
  assert.ok(reply.ok,path);return reply.json();
}
async function rpc(operation,args){
  const reply=await fetch(base+'/__cloud/execute',{method:'POST',headers,
    body:JSON.stringify({operation,args,request_id:randomUUID(),session_id:session})});
  const result=await reply.json();assert.ok(reply.ok,`${operation}: ${result.code}`);return result.value;
}
async function run(argv){
  const job_id=randomUUID();const offsets={stdout:0,stderr:0};let text='';
  await rpc('process.spawn',{job_id,spec:{argv,cwd:'/workspace',env:{PATH:'/usr/local/bin:/usr/bin:/bin',HOME:'/tmp',LANG:'C.UTF-8'},
      stdio:{stdin:'ignore',stdout:{maxBytes:65536},stderr:{maxBytes:2048}},graceMs:2000}});
  for(let i=0;i<190;i++){
    const progress=await rpc('process.poll',{job_id,offsets});
    for(const name of ['stdout','stderr'])if(progress[name]){
      assert.ok(!progress[name].lossy);if(name==='stdout')text+=progress[name].text;offsets[name]=progress[name].nextOffset;
    }
    if(progress.finished&&progress.empty){
      assert.ok(!progress.error);assert.equal(progress.outcome.exitCode,0);
      await rpc('process.forget',{job_id});return text;
    }
    await sleep(250);
  }
  throw Error('synthetic subprocess did not finish');
}

try{
  let ready;
  for(let i=0;i<140;i++){
    if(child?.exitCode!==null&&child?.exitCode!==undefined)throw Error('execution PID1 exited before ready');
    try{
      const response=await fetch(base+'/__cloud/ready',{headers,signal:AbortSignal.timeout(500)});
      if(response.ok){ready=await response.json();break;}
    }catch{}
    await sleep(100);
  }
  assert.equal(ready?.status,'ready');assert.equal(ready.path,'/workspace');
  assert.equal((await fetch(base+'/__cloud/ready')).status,403);
  const setup=`from pathlib import Path
import openpyxl,docx
d=docx.Document();d.add_paragraph('Synthetic office receipt');d.save('/workspace/synthetic.docx')
d=docx.Document();d.add_paragraph("TABLE-START")
t=d.add_table(2,2)
t.cell(0,0).text="Apple";t.cell(0,1).text="7"
t.cell(1,0).text="橙子";t.cell(1,1).text="4"
d.add_paragraph("TABLE-END");d.save('/workspace/synthetic-table.docx')
w=openpyxl.Workbook();w.active['A1']='unique workbook receipt';w.save('/workspace/synthetic.xlsx')
Path('/workspace/synthetic.txt').write_text('synthetic file receipt')`;
  await run(['/opt/office/venv/bin/python','-IBc',setup]);
  const target=await rpc('fs.resolve',{path:'/workspace/synthetic.txt'});
  assert.ok(JSON.stringify(await rpc('fs.readText',{target})).includes('synthetic file receipt'));
  for(const [name,value] of [['synthetic.txt','synthetic file receipt'],['synthetic.docx','Synthetic office receipt'],['synthetic.xlsx','unique workbook receipt']]){
    const row=await rpc('document.read',{file_path:'/workspace/'+name});assert.ok(JSON.stringify(row).includes(value),name);
  }
  const targetDoc=await rpc('fs.resolve',{path:'/workspace/synthetic.docx'});
  const {version}=await rpc('fs.stat',{target:targetDoc});
  const job={mode:'convertTo',session,path:targetDoc.displayPath,extension:'docx',version,options:{format:'pdf'}};
  const pdf=JSON.parse(await run([process.execPath,'/opt/personal-cloud/office-kit-executor.mjs',JSON.stringify(job)]));
  assert.ok(pdf.ok&&pdf.value.bytes>100);
  const pdfTarget=await rpc('fs.resolve',{path:pdf.value.path});
  const signature=await rpc('fs.readByteRange',{target:pdfTarget,offset:0,length:5});
  assert.equal(Buffer.from(signature.base64,'base64').toString(),'%PDF-');
  const row=await rpc('document.read',{file_path:pdf.value.path});assert.ok(JSON.stringify(row).includes('Synthetic office receipt'));
  const table=await rpc('fs.resolve',{path:'/workspace/synthetic-table.docx'});
  const initial=await rpc('fs.stat',{target:table});
  const textJob={mode:'convertTo',session,path:table.displayPath,extension:'docx',version:initial.version,options:{format:'txt'}};
  const text=JSON.parse(await run([process.execPath,'/opt/personal-cloud/office-kit-executor.mjs',JSON.stringify(textJob)]));
  assert.ok(text.ok&&text.value.bytes>0&&text.value.bytes<4096);
  const textTarget=await rpc('fs.resolve',{path:text.value.path});
  const bytes=await rpc('fs.readByteRange',{target:textTarget,offset:0,length:text.value.bytes});
  assert.deepEqual(Buffer.from(bytes.base64,'base64').toString('utf8').trim().split(/[\r\n]+/u),['TABLE-START','Apple\t7','橙子\t4','TABLE-END']);
  assert.equal((await rpc('fs.stat',{target:table})).version,initial.version);
  console.log('EXECUTION_TABLE_TEXT_OK');
  assert.ok(await control('/__cloud/idle-release'));assert.ok(await control('/__cloud/idle-resume'));
  console.log('EXECUTION_FIXTURE_OK authenticated-ready scoped-text docx xlsx pdf native-convert drain resume');
}finally{
  if(child&&child.exitCode===null){const stopped=once(child,'exit');child.kill('SIGTERM');await stopped;}
}
