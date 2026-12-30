import {strict as assert} from 'node:assert';
import {test} from 'node:test';
import {checkOfficeSource,readOfficeBytes} from '../worker/personal-cloud/office-kit-executor.mjs';

test('Office source changes and native input limits preserve their distinct error codes',()=>{
 const info={type:'file',version:'fixture-v1',size:513};
 assert.equal(checkOfficeSource(info,info.version,513),info);
 for(const current of [undefined,{...info,type:'directory'},{...info,version:'fixture-v2'}]){
  assert.throws(()=>checkOfficeSource(current,info.version),{code:'source-changed'});
 }
 assert.throws(()=>checkOfficeSource(info,info.version,512),{code:'input-too-large'});
 assert.throws(()=>checkOfficeSource({...info,size:51*1024**2},info.version),{code:'input-too-large'});
});

test('Office reads are bounded and preserve short reads without returning uninitialized bytes',async()=>{
 const size=512*1024+17, source=Buffer.alloc(size,23);
 const handle={
  stat:async()=>({isFile:()=>true,size}),
  read:async(buf,offset,length,pos)=>{
   assert(length<=256*1024);
   return {bytesRead:source.copy(buf,offset,pos,pos+Math.min(length,128*1024))};
  },
 };
 const signal=new AbortController().signal;
 assert.deepEqual(await readOfficeBytes(handle,size,signal),source);
 await assert.rejects(readOfficeBytes(handle,size-1,signal),{code:'source-changed'});
 await assert.rejects(readOfficeBytes({...handle,read:async()=>({bytesRead:0})},size,signal),{code:'source-changed'});
});

test('Office reads never complete after an abort or an in-flight metadata change',async()=>{
 const cancel=new AbortController();
 let revision=0;
 const handle={
  stat:async()=>({isFile:()=>true,size:1,ctimeMs:revision}),
  read:async buf=>{revision++;buf[0]=1;return {bytesRead:1};},
 };
 await assert.rejects(readOfficeBytes(handle,1,cancel.signal),{code:'source-changed'});
 cancel.abort();
 await assert.rejects(readOfficeBytes(handle,1,cancel.signal),{name:'AbortError'});
});
