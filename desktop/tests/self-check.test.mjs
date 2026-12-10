import assert from 'node:assert/strict';
import test from 'node:test';
import {mkdtemp, readdir, rmdir} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {desktopSelfCheck} from '../shell/maimi/employee-self-check.mjs';

test('live workspace write probe cleans up; diagnostics only request catalog and session',async()=>{
  const workspace=await mkdtemp(join(tmpdir(),'maimi-check-'));
  const urls=[];
  try {
    const result=await desktopSelfCheck({workspace,token:'fixture-secret',hasWps:async()=>true,request:async(url,init)=>{
      urls.push(new URL(url).pathname);
      if(init.method==='HEAD'){
        assert.equal(init.headers.Authorization,undefined);
        return new Response(null,{headers:{'X-Maimi-Service':'gateway'}});
      }
      assert.equal(init.method,'GET'); assert.equal(init.headers.Authorization,'Bearer fixture-secret');
      return Response.json({check:new URL(url).pathname.split('/').pop(),status:'ready'});
    }});
    assert.deepEqual(urls.sort(),['/maimi/download','/v1/personal-cloud/self-check/models','/v1/personal-cloud/self-check/session']);
    assert.equal((result.match(/正常/g)||[]).length,5);
    assert.deepEqual(await readdir(workspace),[]);
    assert.ok(!result.includes(workspace));assert.ok(!result.includes('fixture-secret'));
  }finally{await rmdir(workspace);}
});

test('signed-out and failure diagnostics suppress account data and raw server messages',async()=>{
  let calls=0;
  const result=await desktopSelfCheck({request:async()=>{calls++;return new Response('untrusted text',{status:500,headers:{'X-Maimi-Trace-Id':'untrusted text'}});}});
  assert.equal(calls,1);assert.match(result,/公司网关 · 异常/);assert.match(result,/IAM 登录 · 待确认/);
  assert.ok(!result.includes('untrusted text'));
});

