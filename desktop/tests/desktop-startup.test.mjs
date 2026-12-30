import assert from 'node:assert/strict';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {once} from 'node:events';
import {test} from 'node:test';
import {protectDesktopIdleSockets,startNativeCompanyHost} from '../shell/maimi/native-company-host.mjs';
import {TARGET} from '../shell/maimi/native-build.mjs';
import {prepareDesktopProfile} from '../shell/maimi/profile-state.mjs';

test('only the listening loopback host gets extra idle grace, preserving deadlines',async()=>{
  const server=http.createServer();
  const {keepAliveTimeout,requestTimeout,headersTimeout}=server;
  try {
    server.listen(0,'127.0.0.1');
    await once(server,'listening');
    // Older test runtimes do not expose the Node 24 server property.
    const supportsGrace=typeof server.keepAliveTimeoutBuffer==='number';
    protectDesktopIdleSockets(server);
    assert.equal(server.keepAliveTimeoutBuffer,supportsGrace?12_000:undefined);
    assert.equal(server.keepAliveTimeout,keepAliveTimeout);
    assert.equal(server.requestTimeout,requestTimeout);
    assert.equal(server.headersTimeout,headersTimeout);
    server.keepAliveTimeoutBuffer=18_000;
    protectDesktopIdleSockets(server);
    assert.equal(server.keepAliveTimeoutBuffer,18_000);
  } finally { server.close(); }
});

test('disabled keepalive, nonlocal and unavailable hosts are untouched',()=>{
  for(const alt of [{listening:false},{address:()=>({address:'192.0.2.1'})},{keepAliveTimeout:0}]){
    const server={listening:true,address:()=>({address:'127.0.0.1'}),keepAliveTimeoutBuffer:1_000,keepAliveTimeout:5_000,...alt};
    protectDesktopIdleSockets(server);
    assert.equal(server.keepAliveTimeoutBuffer,1_000);
  }
  protectDesktopIdleSockets(undefined);
});

test('a cancelled launch never enters profile preparation',async()=>{
  const stages=[];
  await assert.rejects(startNativeCompanyHost({},{
    progress:phase=>stages.push(phase),signal:AbortSignal.abort()
  }),{name:'AbortError'});
  assert.deepEqual(stages,[]);
});

test('company profiles disable upstream account notifications together with their account UI provider',async()=>{
  const root=fs.mkdtempSync(path.join(os.tmpdir(),'maimi-profile-account-'));
  const home=process.env.DSH_HOME;
  try {
    const runtimeRoot=path.join(root,'runtime'), profileRoot=path.join(root,'profile');
    process.env.DSH_HOME=path.join(root,'home');
    for(const name of ['dsh','dsh-app-boot','dsh-base','dsh-web-app']){
      const directory=path.join(runtimeRoot,'node_modules','@deepseek-ai',name);
      fs.mkdirSync(directory,{recursive:true});
      fs.writeFileSync(path.join(directory,'package.json'),JSON.stringify({version:TARGET.version}));
    }
    // Stop after defaults are materialized, before loading any runtime or starting the host.
    const prepared=new Error('synthetic profile prepared');
    const options={runtimeRoot,profileRoot,modelBase:'http://127.0.0.1:1234/v1',modelId:'synthetic',managedPlugins:false};
    const overlay=path.join(profileRoot,'.maimi-managed','defaults','company.patch.yml');
    const notifications='ui-account-notifications';
    for(const phase of ['fresh','upgrade']){
      if(phase==='upgrade'){
        const previous=JSON.parse(fs.readFileSync(overlay,'utf8')).filter(row=>row.id!==notifications);
        fs.writeFileSync(overlay,JSON.stringify(previous));
      }
      await assert.rejects(startNativeCompanyHost(options,{
        progress:stage=>{if(stage==='modules')throw prepared;}
      }),error=>error===prepared);
      const patch=JSON.parse(fs.readFileSync(overlay,'utf8'));
      for(const id of ['ui-settings-account',notifications]){
        assert.deepEqual(patch.filter(row=>row.id===id).map(row=>row.disabled),[true],phase+' '+id);
      }
    }
  } finally {
    if(home===undefined)delete process.env.DSH_HOME;
    else process.env.DSH_HOME=home;
    fs.rmSync(root,{recursive:true,force:true});
  }
});

test('managed files retain timestamps unless content changed',()=>{
  const profileRoot=fs.mkdtempSync(path.join(os.tmpdir(),'maimi-profile-startup-'));
  try {
    const options={profileRoot,bundles:['base'],patch:[{id:'model',config:{port:1}}]};
    const {overlay}=prepareDesktopProfile(options);
    const manifest=path.join(path.dirname(overlay),'package.json');
    for(const file of [overlay,manifest])fs.utimesSync(file,1,1);
    const stamp=file=>fs.statSync(file).mtimeMs;
    const before=[overlay,manifest].map(stamp);
    prepareDesktopProfile(options);
    assert.deepEqual([overlay,manifest].map(stamp),before);
    prepareDesktopProfile({...options,patch:[{id:'model',config:{port:2}}]});
    assert.equal(stamp(manifest),before[1]);
    assert.equal(JSON.parse(fs.readFileSync(overlay))[0].config.port,2);
    assert.notEqual(stamp(overlay),before[0]);
  } finally { fs.rmSync(profileRoot,{recursive:true,force:true}); }
});
