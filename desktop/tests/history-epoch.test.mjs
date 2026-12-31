import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {createHash} from 'node:crypto';
import {prepareHistoryEpoch, historyIssue} from '../shell/maimi/history-epoch.mjs';

const database=path.join('sessions','.segments','sessions.sqlite');
test('history errors have distinct, closed recovery categories without exception text',()=>{
 assert.equal(historyIssue(Error('DESKTOP_SCHEDULE_REVIEW_REQUIRED')),'history-schedule');
 assert.equal(historyIssue(Error('DESKTOP_HISTORY_SPACE_REQUIRED')),'history-space');
 assert.equal(historyIssue({code:'ENOSPC'}),'history-space');
 assert.equal(historyIssue({code:'EPERM'}),'history-access');
 assert.equal(historyIssue(Error('private path in SQLite error')),'history-check');
});

test('case variants require an actual Windows file with matching identity',async t=>{
 const home=setup(t);
 routeFixture(home);
 const file=routeFile(home,'alpha');
 const alternate=path.resolve(home,database).replace(/sessions.sqlite$/, 'SESSIONS.SQLITE');
 fs.writeFileSync(file,JSON.stringify({id:'alpha',database:alternate}));
 if(process.platform==='win32'&&fs.existsSync(alternate)){
  const target=await prepareHistoryEpoch(home);
  assert.equal(fs.readFileSync(routeFile(target,'alpha'),'utf8'),routeBytes(target,'alpha'));
  assert.equal(JSON.parse(fs.readFileSync(file,'utf8')).database,alternate);
 }else{
  fs.copyFileSync(path.resolve(home,database),alternate);
  await assert.rejects(prepareHistoryEpoch(home),/MIGRATION_INCOMPLETE/);
 }
});

const epochMarker='.maimi-history-epoch';
const routeFile=(root,id)=>path.join(root,path.dirname(database),createHash('sha256').update(id).digest('hex')+'.json');
const routeBytes=(root,id)=>JSON.stringify({id,database:path.resolve(root,database)})+'\n';

function routeFixture(home,{version=3,app=1146310723}={}){
 const directory=path.dirname(path.join(home,database));
 fs.mkdirSync(directory,{recursive:true});
 const connection=new DatabaseSync(path.join(home,database));
 const table=version===1?'traces':'sessions',column=version===1?'trace_uuid':'session_id';
 try{
  connection.exec('PRAGMA application_id='+app+'; PRAGMA user_version='+version+
    '; CREATE TABLE '+table+'('+column+' TEXT PRIMARY KEY,header TEXT NOT NULL)');
  for(const id of ['alpha','bravo']){
   connection.prepare('INSERT INTO '+table+' VALUES (?,?)').run(id,JSON.stringify({id,version:4}));
   fs.writeFileSync(routeFile(home,id),routeBytes(home,id));
  }
 }finally{connection.close();}
}

test('verified native Segment markers bind to the final v3 path without changing old identities',async t=>{
 for(const version of [1,2,3]){
  const home=setup(t);
  routeFixture(home,{version});
  const next=await prepareHistoryEpoch(home);
  for(const id of ['alpha','bravo']){
   assert.equal(fs.readFileSync(routeFile(home,id),'utf8'),routeBytes(home,id));
   assert.equal(fs.readFileSync(routeFile(next,id),'utf8'),routeBytes(next,id));
  }
  assert.equal(JSON.parse(read(next,epochMarker)).routeVersion,1);
  assert.equal(await prepareHistoryEpoch(home),next);
 }
});

test('a pre-release snapshot with mixed old and current markers is repaired only on the new branch',async t=>{
 const home=setup(t);
 routeFixture(home);
 const next=await prepareHistoryEpoch(home);
 const meta=JSON.parse(read(next,epochMarker));
 delete meta.routeVersion;
 fs.writeFileSync(path.join(next,epochMarker),JSON.stringify(meta));
 fs.copyFileSync(routeFile(home,'alpha'),routeFile(next,'alpha'));
 const unchanged=fs.statSync(routeFile(next,'bravo'),{bigint:true}).ino;
 const wrong=path.join(next,path.dirname(database),'bad.json');
 fs.writeFileSync(wrong,'{}');
 await assert.rejects(prepareHistoryEpoch(home),/MIGRATION_INCOMPLETE/);
 assert.equal(fs.readFileSync(routeFile(next,'alpha'),'utf8'),routeBytes(home,'alpha'));
 assert.equal(read(next,epochMarker),JSON.stringify(meta));
 fs.unlinkSync(wrong);
 assert.equal(await prepareHistoryEpoch(home),next);
 assert.equal(fs.readFileSync(routeFile(next,'alpha'),'utf8'),routeBytes(next,'alpha'));
 assert.equal(fs.readFileSync(routeFile(home,'alpha'),'utf8'),routeBytes(home,'alpha'));
 assert.equal(fs.statSync(routeFile(next,'bravo'),{bigint:true}).ino,unchanged);
 assert.equal(JSON.parse(read(next,epochMarker)).routeVersion,1);
});

test('unsafe, unknown or inconsistent Segment identities never publish a new snapshot',async t=>{
 for(const kind of ['foreign','extra-key','file','absent','header','db','app','malformed']){
  const home=setup(t);
  routeFixture(home,kind==='db'?{version:4}:kind==='app'?{app:1}:{});
  const file=routeFile(home,'alpha');
  if(kind==='foreign')fs.writeFileSync(file,routeBytes(path.dirname(home),'alpha'));
  if(kind==='extra-key')fs.writeFileSync(file,JSON.stringify({...JSON.parse(routeBytes(home,'alpha')),version:2}));
  if(kind==='file')fs.writeFileSync(file,routeBytes(home,'bravo'));
  if(kind==='malformed')fs.writeFileSync(file,'{bad');
  if(kind==='absent')fs.writeFileSync(routeFile(home,'no-row'),routeBytes(home,'no-row'));
  if(kind==='header'){
   const db=new DatabaseSync(path.join(home,database));
   try{db.prepare('UPDATE sessions SET header=? WHERE session_id=?').run('{"id":"bravo"}','alpha');}
   finally{db.close();}
  }
  const original=fs.readFileSync(file);
  await assert.rejects(prepareHistoryEpoch(home),/MIGRATION_INCOMPLETE/);
  assert.deepEqual(fs.readFileSync(file),original);
  assert.equal(fs.existsSync(path.join(home,'history-v3')),false);
 }
});

test('a route without its database or an unsupported epoch marker fails closed',async t=>{
 const home=setup(t);
 fs.mkdirSync(path.dirname(path.join(home,database)),{recursive:true});
 fs.writeFileSync(routeFile(home,'missing'),routeBytes(home,'missing'));
 await assert.rejects(prepareHistoryEpoch(home),/MIGRATION_INCOMPLETE/);
 const clean=setup(t),next=await prepareHistoryEpoch(clean);
 const metadata=JSON.parse(read(next,epochMarker));
 metadata.routeVersion=5;
 fs.writeFileSync(path.join(next,epochMarker),JSON.stringify(metadata));
 await assert.rejects(prepareHistoryEpoch(clean),/MIGRATION_INCOMPLETE/);
 assert.equal(read(next,epochMarker),JSON.stringify(metadata));
});
const workspace=path.join('storages','workspace.json');
const read=(home,name)=>fs.readFileSync(path.join(home,name),'utf8');
function setup(t){
 const root=fs.mkdtempSync(path.join(os.tmpdir(),'maimi-epoch-test-'));
 t.after(()=>fs.rmSync(root,{recursive:true,force:true}));
 const home=path.join(root,'account-1');
 fs.mkdirSync(home);
 return home;
}
function seed(home){
 fs.mkdirSync(path.join(home,'storages'));
 fs.mkdirSync(path.dirname(path.join(home,database)),{recursive:true});
 const registry={unit:{name:'workspace',version:2},tables:{workspaces:{
   a:{path:'folder one'},b:{path:'中文 目录'},
 }}};
 fs.writeFileSync(path.join(home,workspace),JSON.stringify(registry));
 fs.writeFileSync(path.join(home,'storages','session_auto_resume.json'),'{}');
 fs.writeFileSync(path.join(home,'storages','permissions.json'),'fixture');
 fs.writeFileSync(path.join(home,'sessions','attachment.bin'),'demo');
 fs.mkdirSync(path.join(home,'attachments','v1'),{recursive:true});
 fs.writeFileSync(path.join(home,'attachments','v1','image.bin'),'synthetic');
 const db=new DatabaseSync(path.join(home,database));
 db.exec("PRAGMA journal_mode=WAL; CREATE TABLE events(type TEXT); INSERT INTO events VALUES ('message');");
 return db;
}

test('workspace and WAL snapshot isolate two directories and later events from downgrade',async t=>{
 const old=setup(t),db=seed(old);
 try{
  const original=read(old,workspace);
  assert(fs.statSync(path.join(old,database+'-wal')).size>0);
  const next=await prepareHistoryEpoch(old);
  assert.equal(read(next,workspace),original);
  assert.equal(read(next,'sessions/attachment.bin'),'demo');
  assert.equal(read(next,'attachments/v1/image.bin'),'synthetic');
  fs.writeFileSync(path.join(next,'attachments/v1/image.bin'),'v3');
  assert.equal(read(old,'attachments/v1/image.bin'),'synthetic');
  assert.equal(read(next,'storages/session_auto_resume.json'),'{}');
  assert(!fs.existsSync(path.join(next,'storages/permissions.json')));
  const migrated=new DatabaseSync(path.join(next,database));
  try{
   assert.equal(migrated.prepare('SELECT COUNT(*) n FROM events').get().n,1);
   migrated.exec("INSERT INTO events VALUES ('environment/change')");
  }finally{migrated.close();}
  fs.writeFileSync(path.join(next,workspace),JSON.stringify({unit:{name:'workspace',version:3},tables:{
   workspaces:{a:{defaultEnvironmentId:'one'},b:{defaultEnvironmentId:'two'}},environments:{one:{},two:{}},
  }}));
  assert.equal(read(old,workspace),original);
  assert.equal(db.prepare('SELECT COUNT(*) n FROM events').get().n,1);
  db.exec("INSERT INTO events VALUES ('rollback')");
  assert.equal(await prepareHistoryEpoch(old),next);
  const resumed=new DatabaseSync(path.join(next,database),{readOnly:true});
  try{
   assert.deepEqual(resumed.prepare('SELECT type FROM events ORDER BY rowid').all().map(r=>r.type),
    ['message','environment/change']);
  }finally{resumed.close();}
  assert.equal(JSON.parse(read(next,workspace)).unit.version,3);
 }finally{db.close();}
});

test('fresh accounts are isolated and never adopt another owner',async t=>{
 const home=setup(t),target=await prepareHistoryEpoch(home);
 assert.equal(await prepareHistoryEpoch(home),target);
 const other=path.join(path.dirname(home),'account-2');
 fs.mkdirSync(other);
 fs.renameSync(target,path.join(other,'history-v3'));
 await assert.rejects(prepareHistoryEpoch(other),/MIGRATION_INCOMPLETE/);
});

test('incomplete and unsupported registries fail before publication',async t=>{
 const home=setup(t);
 seed(home).close();
 fs.writeFileSync(path.join(home,workspace),'{"unit":{"name":"workspace","version":4}}');
 await assert.rejects(prepareHistoryEpoch(home),/MIGRATION_INCOMPLETE/);
 assert(!fs.existsSync(path.join(home,'history-v3')));
});

test('corrupt source database leaves the old history in place without publishing a snapshot',async t=>{
 const home=setup(t);
 seed(home).close();
 fs.writeFileSync(path.join(home,database),'fixture-invalid-sqlite');
 await assert.rejects(prepareHistoryEpoch(home));
 assert.equal(read(home,database),'fixture-invalid-sqlite');
 assert(!fs.readdirSync(home).some(name=>name.includes('history-v3')));
});

test('linked session folders and cancellation never enter the copy',async t=>{
 const home=setup(t),outside=path.join(path.dirname(home),'outside');
 fs.mkdirSync(outside);
 fs.symlinkSync(outside,path.join(home,'sessions'),process.platform==='win32'?'junction':'dir');
 await assert.rejects(prepareHistoryEpoch(home),/MIGRATION_INCOMPLETE/);
 await assert.rejects(prepareHistoryEpoch(home,AbortSignal.abort()),{name:'AbortError'});
 assert.deepEqual(fs.readdirSync(outside),[]);
});

const schedule=path.join('storages','schedule.json');
function fixtureSchedule(home){
 fs.mkdirSync(path.join(home,'storages'),{recursive:true});
 const tasks={};
 for(const [status,year] of [['active',2099],['ended',2020],['paused',2020],['inactive',2020]]){
  const id='fixture-'+status;
  tasks[id]={status,record:{id,kind:'at',title:'offline fixture',prompt:'fixture',
    scheduledAt:year+'-01-01T00:00:00.000Z'}};
 }
 const state={unit:{name:'schedule',version:2},global:null,tables:{tasks}};
 fs.writeFileSync(path.join(home,schedule),JSON.stringify(state));
 return state;
}

test('a v2 task store is copied exactly once without activating or restoring deleted tasks',async t=>{
 const home=setup(t),state=fixtureSchedule(home);
 const original=read(home,schedule);
 const next=await prepareHistoryEpoch(home);
 assert.equal(read(next,schedule),original);
 state.unit.version=3;
 delete state.tables.tasks['fixture-ended'];
 state.tables.tasks['fixture-active'].status='ended';
 fs.writeFileSync(path.join(next,schedule),JSON.stringify(state));
 assert.equal(await prepareHistoryEpoch(home),next);
 assert.deepEqual(JSON.parse(read(next,schedule)),state);
 assert.equal(read(home,schedule),original);
});

test('personal skills, private settings and distribution receipts remain account-owned',async t=>{
 const home=setup(t);
 fs.mkdirSync(path.join(home,'skills','fixture'),{recursive:true});
 const files=['skills/fixture/SKILL.md','company-plugin-receipts.v1.json','.credentials.yaml'];
 for(const name of files)fs.writeFileSync(path.join(home,name),'synthetic');
 const next=await prepareHistoryEpoch(home);
 for(const name of files){
  assert.equal(read(home,name),'synthetic');
  assert(!fs.existsSync(path.join(next,name)));
 }
});

test('ambiguous one-shot delivery is never silently armed during migration',async t=>{
 const home=setup(t),state=fixtureSchedule(home);
 const task=state.tables.tasks['fixture-active'];
 const receipt={scheduledAt:task.record.scheduledAt,deliveredAt:task.record.scheduledAt,messageId:'fixture'};
 for(const evidence of [{pendingDelivery:{targetSessionId:'fixture'}},{lastDelivery:receipt},
                        {deliveryHistory:{records:[receipt]}}]){
  const copy=structuredClone(state);
  Object.assign(copy.tables.tasks['fixture-active'],evidence);
  fs.writeFileSync(path.join(home,schedule),JSON.stringify(copy));
  await assert.rejects(prepareHistoryEpoch(home),/SCHEDULE_REVIEW_REQUIRED/);
  assert(!fs.existsSync(path.join(home,'history-v3')));
  assert.equal(read(home,schedule),JSON.stringify(copy));
 }
});

test('unknown schedule versions and unexpectedly missing snapshots fail closed',async t=>{
 const home=setup(t),state=fixtureSchedule(home);
 state.unit.version=4;
 fs.writeFileSync(path.join(home,schedule),JSON.stringify(state));
 await assert.rejects(prepareHistoryEpoch(home),/MIGRATION_INCOMPLETE/);
 fixtureSchedule(home);
 const next=await prepareHistoryEpoch(home);
 fs.unlinkSync(path.join(next,schedule));
 await assert.rejects(prepareHistoryEpoch(home),/MIGRATION_INCOMPLETE/);
 assert(!fs.existsSync(path.join(next,schedule)));
});
