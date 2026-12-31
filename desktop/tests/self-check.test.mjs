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
    const result=await desktopSelfCheck({workspace,token:'fixture-secret',request:async(url,init)=>{
      urls.push(new URL(url).pathname);
      if(init.method==='HEAD'){
        assert.equal(init.headers.Authorization,undefined);
        return new Response(null,{headers:{'X-Maimi-Service':'gateway'}});
      }
      assert.equal(init.method,'GET'); assert.equal(init.headers.Authorization,'Bearer fixture-secret');
      return Response.json({check:new URL(url).pathname.split('/').pop(),status:'ready'});
    }});
    assert.deepEqual(urls.sort(),['/maimi/download','/v1/personal-cloud/self-check/models','/v1/personal-cloud/self-check/session']);
    assert.equal((result.match(/正常/g)||[]).length,4);
    assert.doesNotMatch(result,/WPS|文档读取器|内置样本/);
    assert.deepEqual(await readdir(workspace),[]);
    assert.ok(!result.includes(workspace));assert.ok(!result.includes('fixture-secret'));
  }finally{await rmdir(workspace);}
});

test('signed-out and failure diagnostics suppress account data and raw server messages',async()=>{
  let calls=0;
  const result=await desktopSelfCheck({request:async()=>{calls++;return new Response('untrusted text',{status:500,headers:{'X-Maimi-Trace-Id':'untrusted text'}});}});
  assert.equal(calls,2);assert.match(result,/登录接口 · 未确认/);assert.match(result,/公司网关 · 异常/);assert.match(result,/IAM 登录 · 待确认/);
  assert.ok(!result.includes('untrusted text'));
});

test('workspace failures remain visible without a skill lookup or private path', async () => {
  const result=await desktopSelfCheck({workspace:join(tmpdir(),'missing-'+Date.now(),'private-folder'),
    request:async()=>new Response(null,{headers:{'X-Maimi-Service':'gateway'}})});
  assert.match(result,/本机工作目录 · 异常/);
  assert.doesNotMatch(result,/private-folder|WPS|文档读取器/);
});

test('before sign-in a working download page cannot hide a failing login endpoint',async()=>{
  const seen=[];
  const result=await desktopSelfCheck({request:async(url,opts)=>{
    seen.push(opts.method);
    assert.equal(opts.headers.Authorization,undefined);
    if(opts.method==='HEAD') return new Response(null,{headers:{'X-Maimi-Service':'gateway'}});
    assert.equal(opts.credentials,'omit');
    assert.equal(opts.redirect,'error');
    assert.match(url,/\/v1\/desktop\/auth\/session\?capabilities=remembered-login-v1$/);
    return new Response('private response',{status:503,headers:{'X-Maimi-Trace-Id':'a'.repeat(32)}});
  }});
  assert.deepEqual(seen,['HEAD','GET']);
  assert.match(result,/公司网关 · 正常/);
  assert.match(result,/登录接口 · 未确认　HTTP 503　诊断码 a{32}/);
  assert.doesNotMatch(result,/private response/);
});

test('anonymous diagnostics distinguish gateway status from login and never create a login flow',async()=>{
  for(const valid of [false,true]){
    const result=await desktopSelfCheck({request:async(url,options)=>{
      if(options.method==='HEAD')return new Response(null,{headers:{'X-Maimi-Service':'gateway'}});
      assert.equal(options.method,'GET');
      return valid ? Response.json({protocol:1,remembered_login:true}) : new Response('proxy credentials');
    }});
    assert.match(result,valid?/登录接口 · 可连接/:/登录接口 · 未确认/);
    assert.match(result,/IAM 登录 · 待确认/);
    assert.doesNotMatch(result,/proxy credentials/);
  }
});
