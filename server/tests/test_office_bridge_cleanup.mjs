import {test} from 'node:test';
import {strict as assert} from 'node:assert';
import {createHash,randomUUID} from 'node:crypto';
import {readFile} from 'node:fs/promises';

// Replace only the proprietary Office runtime and session hooks in this fixture.
const source=await readFile(new URL('../worker/personal-cloud/office-kit-bridge.mjs',import.meta.url),'utf8');
const fixture=source
 .replace("import {withAttachmentScope} from './native-attachment-plugin.mjs';",
          'const withAttachmentScope=(_,next)=>next();')
 .replace("import {captureToolScope} from './native-task-context.mjs';",
          'const captureToolScope=agent=>({rootSessionId:agent.session.id});')
 .replace(/^const \{OfficeKit,OfficeKitError\}=.*$/m,'class OfficeKit{}; class OfficeKitError extends Error{};');
const bridge=await import('data:text/javascript;base64,'+Buffer.from(fixture).toString('base64'));

test('render cancellation still cleans the exact staged result with an independent deadline',async()=>{
 const session=randomUUID(),agent={session:{id:session}};
 const folder='/workspace/.maimi-office-kit-'+createHash('sha256').update(session).digest('hex').slice(0,24)+'/out-0';
 const request={source:{key:JSON.stringify([session,'/workspace/example.docx']),version:'v1'},extension:'docx',
                maxBytes:1024,maxImages:1,maxDimension:64,maxPixels:4096};
 const caller=new AbortController();
 const calls=[];
 let hook,kit;
 const ctx={
  on(event,callback){assert.equal(event,'tools/execute');hook=callback;},
  plugin(Kit){kit=new Kit(ctx,{});},
  subprocess:{spawn(options){
   const job=JSON.parse(options.argv[2]);
   calls.push(job.mode);
   if(job.mode==='renderImages'){
    assert.equal(options.signal,caller.signal);
    caller.abort();
   }else{
    assert.equal(job.mode,'cleanup');
    assert.equal(job.session,session);
    assert.equal(job.directory,folder);
    assert.notEqual(options.signal,caller.signal);
    assert.equal(options.signal.aborted,false);
   }
   const text=JSON.stringify({ok:true,value:{directory:folder,images:[]}});
   return {done:Promise.resolve(),collected:{stdout:{readFrom:()=>({text})}}};
  }},
 };
 bridge.apply(ctx);
 await assert.rejects(hook({name:'office_render',agent},()=>kit.renderImages(request,caller.signal)),{name:'AbortError'});
 assert.deepEqual(calls,['renderImages','cleanup']);
});
