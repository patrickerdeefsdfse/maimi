import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createWorkspaceBackend} from '../worker/personal-cloud/workspace-backend.mjs';
const d={name:'workspace',version:3,compatibleVersions:[2],tables:['workspaces','environments'],hasGlobal:true};
const env={resources:[{kind:'dir',path:'/workspace'}],createdAt:'2026-12-01T01:00:00Z',updatedAt:'2026-12-01T02:00:00Z'};
const ws={title:'云端工作区',defaultEnvironmentId:'env',sessionIds:['session-1'],createdAt:env.createdAt,updatedAt:env.updatedAt};
const reordered = v=>Array.isArray(v)?v.map(reordered):v&&typeof v==='object'?Object.fromEntries(Object.keys(v).sort((a,b)=>b.localeCompare(a)).map(k=>[k,reordered(v[k])])):v;
function fixture(state={}){
 const db={revision:'0',value:state},failures=[];
 const transport={load:async()=>structuredClone(db), compareAndSwap:async({value,expected_revision})=>{
   assert.equal(expected_revision,db.revision);
   assert.deepEqual(Object.keys(value.tables),['workspaces']);
   db.value=reordered(value);db.revision=String(Number(expected_revision)+1);
   return {acknowledged:true,revision:db.revision};
 }};
 const open=async(descriptor=d)=>createWorkspaceBackend(transport,{onFatal:err=>failures.push(err.message)}).kv.open(descriptor);
 return {db,open,failures,transport};
}
test('interrupted projection with null singleton tolerates JSONB key reordering',async()=>{
 const f=fixture(),a=await f.open();
 await a.putRecord('environments','env',env);await a.close();
 assert.deepEqual(Object.keys(f.db.value.global),['workspaceIds','initialized','_maimiWorkspaceV3']);
 const b=await f.open();assert.deepEqual(await b.loadAll(),{tables:{workspaces:{},environments:{env}},global:null});
 await b.putRecord('workspaces','w',ws);
 const global={initialized:true,workspaceIds:['w'],archivedSessionIds:[],pinnedSessionIds:['session-1']};
 await b.setGlobal(global);
 const c=await f.open();assert.deepEqual(await c.loadAll(),{tables:{workspaces:{w:ws},environments:{env}},global});
 assert.equal(f.db.value.tables.workspaces.w.path,'/workspace');
 assert.equal(f.db.value.tables.workspaces.w.defaultEnvironmentId,undefined);
});
test('legacy singleton rewrite keeps the complete directory record intact',async()=>{
 const f=fixture(),a=await f.open();
 await a.putRecord('environments','env',env);await a.putRecord('workspaces','w',ws);
 const global={initialized:true,workspaceIds:['w'],archivedSessionIds:['session-1']};
 await a.setGlobal(global);await a.close();
 f.db.value.global=global;const b=await f.open(),data=await b.loadAll();
 const {defaultEnvironmentId,...old}=ws;
 assert.deepEqual(data,{tables:{workspaces:{w:{...old,path:'/workspace'}},environments:{}},global});
});
test('invalid environment, missing link or unknown descriptor cannot commit',async()=>{
 for (const [name,key,value] of [['environments','env',{...env,resources:[]}],['workspaces','w',ws]]){
  const f=fixture(),a=await f.open();
  await assert.rejects(a.putRecord(name,key,value),/WORKSPACE_STORAGE_UNCERTAIN_OR_FENCED/);
  assert.equal(f.db.revision,'0');
  assert.equal(f.failures.length,1);
 }
 await assert.rejects(fixture().open({...d,version:4}),/WORKSPACE_DESCRIPTOR_REFUSED/);
});
test('stale writer and incomplete acknowledgement preserve revision fencing',async()=>{
 const f=fixture(),a=await f.open(),b=await f.open();
 await a.putRecord('environments','env',env);
 await assert.rejects(b.putRecord('environments','env',env),/WORKSPACE_STORAGE_UNCERTAIN_OR_FENCED/);
 assert.equal(f.db.revision,'1');assert.equal(f.failures.length,1);
 const h=fixture(),c=await h.open();h.transport.compareAndSwap=async()=>({revision:'1'});
 await assert.rejects(c.putRecord('environments','env',env),/WORKSPACE_STORAGE_UNCERTAIN_OR_FENCED/);
 await assert.rejects(c.loadAll(),/WORKSPACE_STORAGE_UNCERTAIN_OR_FENCED/);
 assert.equal(h.failures.length,1);
});
