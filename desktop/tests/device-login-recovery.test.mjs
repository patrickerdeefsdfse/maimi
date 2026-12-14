import {test} from 'node:test';
import assert from 'node:assert/strict';
import {randomUUID} from 'node:crypto';
import fs from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';

const root=process.env.MAIMI_TEST_INSTALLED_APP ?? resolve(import.meta.dirname,'../shell');
const modulePath=relative=>join(root,'maimi',relative);
const {createCompanyDeviceLogin}=await import(pathToFileURL(modulePath('company-device-login.mjs')));
const load=createRequire(import.meta.url);
const {createRememberedStore}=load(modulePath('company-auth/remembered-store.cjs'));
const realApi=load(modulePath('company-auth/auth.cjs'));
const options={openBrowser:async()=>{}};
function fixture(t) {
 const dir=fs.mkdtempSync(join(tmpdir(),'maimi-device-test-'));
 const directory=join(dir,'device-auth');
 fs.mkdirSync(directory);
 t.after(()=>fs.rmSync(dir,{force:true,recursive:true}));
 const file=join(directory,'remembered-device-v1.bin');
 const marker=join(directory,'remembered-device-v1.signed-out');
 const vault=new Map();
 const safeStorage={
  isEncryptionAvailable:()=>true,
  encryptString(text){const id=randomUUID();vault.set(id,text);return Buffer.from(id);},
  decryptString(data){return vault.get(data.toString());},
 };
 const store=createRememberedStore({directory,safeStorage});
 const calls={browser:0,enroll:0,resume:0,signOut:0,revoke:0};
 const session=()=>({user:{user_no:'fixture',account_no:'fixture'},remembered:{expiresAt:0}});
 const api={
  capabilities:async()=>true,
  signIn:async(_open,{device})=>{
   calls.browser++;
   if(device){calls.enroll++;return session();}
   return {user:session().user};
  },
  resumeDevice:async()=>{calls.resume++;return session();},
  signOut:async()=>{calls.signOut++;},revokeDevice:async()=>{calls.revoke++;},
 };
 const login=()=>createCompanyDeviceLogin({directory,safeStorage,api});
 const enroll=async()=>{const first=login();await first.authenticate(options);await first.stop();};
 return {api,session,login,enroll,calls,safeStorage,store,file,marker,dir,directory};
}

for(const mode of ['locked','decrypt-failed','invalid-json','invalid-document']){
 test('browser sign-in leaves the original proof and rotation intact when '+mode,async t=>{
  const x=fixture(t);
  await x.enroll();
  const initial=fs.readFileSync(x.file);
  const original={...x.safeStorage};
  if(mode==='locked')x.safeStorage.isEncryptionAvailable=()=>false;
  else x.safeStorage.decryptString=()=>{
   if(mode==='decrypt-failed')throw Error('fixture');
   return mode==='invalid-json'?'{':'{"schema":99}';
  };
  for(let attempt=0;attempt<2;attempt++){
   const login=x.login();
   const auth=await login.authenticate(options);
   assert.equal(auth.remembered,undefined);
   await login.stop();
   assert.ok(initial.equals(fs.readFileSync(x.file)));
   assert.equal(fs.existsSync(x.marker),false);
  }
  assert.equal(x.calls.enroll,1);
  assert.equal(x.calls.browser,3);
  assert.equal(x.calls.resume,0);
  Object.assign(x.safeStorage,original);
  const login=x.login();await login.authenticate(options);await login.stop();
  assert.equal(x.calls.resume,1);assert.equal(x.calls.enroll,1);
 });
}

test('explicit sign-out in browser-only mode prevents later resumption of the old proof',async t=>{
 const x=fixture(t);
 await x.enroll();
 const initial=fs.readFileSync(x.file);
 const decrypt=x.safeStorage.decryptString;
 x.safeStorage.decryptString=()=>{throw Error('unreadable');};
 const login=x.login();
 const auth=await login.authenticate(options);
 login.blockResume();
 assert.equal(await login.signOut(auth),false);
 await login.stop();
 assert.ok(initial.equals(fs.readFileSync(x.file)));
 assert.ok(fs.existsSync(x.marker));assert.equal(x.calls.signOut,1);
 x.safeStorage.decryptString=decrypt;
 const next=x.login();await next.authenticate(options);await next.stop();
 assert.equal(x.calls.revoke,1);assert.equal(x.calls.resume,0);assert.equal(x.calls.enroll,2);
});

test('network failure keeps the pending rotation and never opens a second browser',async t=>{
 const x=fixture(t);
 await x.enroll();
 const login=x.login();
 let pending;
 x.api.resumeDevice=async record=>{
  pending=record.pending;
  throw Object.assign(Error('offline'),{status:503,code:'DEVICE_RECORD_INVALID'});
 };
 await assert.rejects(login.authenticate(options),/offline/);
 assert.equal(x.calls.browser,1);
 x.api.resumeDevice=async record=>{
  assert.ok(record.pending.requestId===pending.requestId && record.pending.nextToken===pending.nextToken);
  return x.session();
 };
 await login.authenticate(options);await login.stop();
 assert.equal(x.store.read().active.pending,null);
 assert.equal(x.calls.browser,1);
});

for(const field of ['user_no','account_no']){
 test('reject a changed '+field+' before adopting any replacement identity',async t=>{
  const x=fixture(t);await x.enroll();
  const login=x.login();
  const active=x.store.read().active;
  const changed=x.session();changed.user[field]='different';
  x.api.resumeDevice=async()=>changed;
  await assert.rejects(login.authenticate(options),/DEVICE_SUBJECT_MISMATCH/);
  const pending=x.store.read().active;
  assert.ok(pending.token===active.token && pending.user[field]===active.user[field] && !!pending.pending);
  const fetch=globalThis.fetch;
  t.after(()=>{globalThis.fetch=fetch;});
  globalThis.fetch=async()=>Response.json({token_type:'bearer',access_token:'fixture',expires_in:60,user:changed.user,
   device_id:active.deviceId,device_expires_at:0});
  x.api.resumeDevice=realApi.resumeDevice;
  await assert.rejects(login.authenticate(options),/设备续登身份无效/);
  await login.stop();
  assert.equal(x.calls.browser,1);
  assert.ok(x.store.read().active.pending.requestId===pending.pending.requestId);
 });
}

for(const anomaly of ['proof-directory','marker-directory','oversize','directory-link','broken-link']){
 test('reject unsafe storage before fallback for '+anomaly,async t=>{
  const x=fixture(t);
  if(anomaly==='proof-directory')fs.mkdirSync(x.file);
  if(anomaly==='marker-directory'){fs.mkdirSync(x.marker);fs.writeFileSync(x.file,'corrupt');}
  if(anomaly==='oversize')fs.writeFileSync(x.file,Buffer.alloc(65537));
  if(anomaly.endsWith('link')){
   const other=join(x.dir,'other');
   fs.mkdirSync(other);
   const link=anomaly==='directory-link'?x.directory:x.file;
   if(link===x.directory)fs.rmdirSync(link);
   fs.symlinkSync(other,link,process.platform==='win32'?'junction':'dir');
   if(anomaly==='broken-link')fs.rmdirSync(other);
  }
  for(const available of [true,false]){
   x.safeStorage.isEncryptionAvailable=()=>available;
   await assert.rejects(x.login().authenticate(options),{code:'DEVICE_STORAGE_INVALID'});
  }
  assert.equal(x.calls.browser,0);assert.equal(x.calls.resume,0);
 });
}

test('I/O refusal is distinct from a decryption failure',async t=>{
 const x=fixture(t);await x.enroll();
 const io={...fs,readFileSync:()=>{throw Object.assign(Error('denied'),{code:'EACCES'});}};
 const store=createRememberedStore({directory:x.directory,safeStorage:x.safeStorage,io});
 assert.throws(()=>store.read(),{code:'EACCES'});
});
