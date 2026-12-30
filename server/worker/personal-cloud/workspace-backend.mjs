// Candidate backend factory only. Production registration/auth transport is not enabled.
import {randomUUID} from 'node:crypto';
const clone=value=>JSON.parse(JSON.stringify(value));
const fail=code=>{throw new Error(code);};
const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);

// The 0.4 registry works with two tables. The gateway and 0.3 workers
// still own a v2 document: keep its path and all recovery markers intact.
// A namespaced extension to the registry singleton carries v3-only data.
// If 0.3 rewrites the singleton, native migrate-v2 reconstructs one
// environment per directory when the next 0.4 host starts.
const extension='_maimiWorkspaceV3';
const record=v=>v!==null&&typeof v==='object'&&!Array.isArray(v);
const validId=v=>typeof v==='string'&&/^[A-Za-z0-9][A-Za-z0-9_-]{0,199}$/.test(v)&&!['constructor','prototype','__proto__'].includes(v);
function checkEnvironment(id,v){
 if(!validId(id)||!record(v)||!Array.isArray(v.resources)||v.resources.length!==1||
    v.resources[0]?.kind!=='dir'||v.resources[0]?.path!=='/workspace'||
    typeof v.createdAt!=='string'||typeof v.updatedAt!=='string')fail('WORKSPACE_ENVIRONMENT_INVALID');
}
function document(value){
 if(!record(value))fail('WORKSPACE_SNAPSHOT_INVALID');
 if(!Object.keys(value).length)return {tables:{workspaces:{},environments:{}},global:null};
 if(!same(Object.keys(value).sort(),['global','tables'])||!record(value.tables)||
    !same(Object.keys(value.tables),['workspaces'])||!record(value.tables.workspaces)||
    (value.global!==null&&!record(value.global)))fail('WORKSPACE_SNAPSHOT_INVALID');
 const data=clone(value), {workspaces}=data.tables;
 for(const [id,v] of Object.entries(workspaces)){
  if(!validId(id)||!record(v)||v.path!=='/workspace'||Object.hasOwn(v,'defaultEnvironmentId'))fail('WORKSPACE_SNAPSHOT_INVALID');
 }
 data.tables.environments={};
 if(!data.global||!Object.hasOwn(data.global,extension))return data;
 const meta=data.global[extension];
 delete data.global[extension];
 if(!record(meta)||meta.version!==1||!record(meta.links)||!record(meta.environments)||
    typeof meta.nullGlobal!=='boolean')fail('WORKSPACE_EXTENSION_INVALID');
 if(meta.nullGlobal){
  if(Object.keys(data.global).length!==2||data.global.initialized!==false||
     !Array.isArray(data.global.workspaceIds)||data.global.workspaceIds.length!==0)fail('WORKSPACE_EXTENSION_INVALID');
  data.global=null;
 }
 for(const [id,v] of Object.entries(meta.environments))checkEnvironment(id,v);
 for(const [id,envId] of Object.entries(meta.links)){
  if(!validId(id)||!validId(envId)||!Object.hasOwn(meta.environments,envId)||
     !Object.hasOwn(workspaces,id))fail('WORKSPACE_LINK_INVALID');
  delete workspaces[id].path;
  workspaces[id].defaultEnvironmentId=envId;
 }
 data.tables.environments=meta.environments;
 return data;
}
function project(value){
 const data=clone(value), {workspaces,environments}=data.tables, links={};
 if(data.global!==null&&(!record(data.global)||Object.hasOwn(data.global,extension)))fail('WORKSPACE_GLOBAL_INVALID');
 for(const [id,v] of Object.entries(environments))checkEnvironment(id,v);
 for(const [id,v] of Object.entries(workspaces)){
  if(!validId(id)||!record(v))fail('WORKSPACE_RECORD_INVALID');
  if(Object.hasOwn(v,'defaultEnvironmentId')){
   const envId=v.defaultEnvironmentId;
   if(!validId(envId)||!Object.hasOwn(environments,envId)||Object.hasOwn(v,'path'))fail('WORKSPACE_LINK_INVALID');
   links[id]=envId;
   delete v.defaultEnvironmentId;
   v.path=environments[envId].resources[0].path;
  }
  if(v.path!=='/workspace')fail('WORKSPACE_RECORD_INVALID');
 }
 delete data.tables.environments;
 if(Object.keys(environments).length){
  const nullGlobal=data.global===null;
  if(nullGlobal)data.global={initialized:false,workspaceIds:[]};
  data.global[extension]={version:1,nullGlobal,links,environments};
 }
 return data;
}
function revision(value){if(typeof value!=='string'||!/^\d+$/.test(value)||BigInt(value)>=2n**63n)fail('WORKSPACE_REVISION_INVALID');return value;}
function strictJSON(value){
 const seen=new Set();
 function visit(v){
  if(v===null||typeof v==='string'||typeof v==='boolean')return;
  if(typeof v==='number'&&Number.isFinite(v))return;
  if(typeof v!=='object'||seen.has(v)||(!Array.isArray(v)&&Object.getPrototypeOf(v)!==Object.prototype&&Object.getPrototypeOf(v)!==null))fail('WORKSPACE_VALUE_INVALID');
  // Native rc5 global mutations carry optional properties with undefined.
  // Match the shipped JSON backend: omit those object keys, never coerce
  // non-finite numbers or silently turn an undefined array entry into null.
  seen.add(v);for(const x of Object.values(v)){if(x===undefined&&!Array.isArray(v))continue;visit(x);}seen.delete(v);
 }
 visit(value);return clone(value);
}
export function createWorkspaceBackend(transport,{onFatal}){
 if(typeof transport?.load!=='function'||typeof transport?.compareAndSwap!=='function'||typeof onFatal!=='function')fail('WORKSPACE_BACKEND_CONFIGURATION_REQUIRED');
 let closed=false,closing=false,opened=false,unit=null,poison=null;
 function healthy(){if(poison)throw poison;if(closed)fail('WORKSPACE_BACKEND_CLOSED');}
 function fatal(error){
  if(!poison){poison=Error('WORKSPACE_STORAGE_UNCERTAIN_OR_FENCED',{cause:error});queueMicrotask(()=>{try{onFatal(poison);}catch{}});}
  return poison;
 }
 const backend={get failed(){return Boolean(poison);},kv:{async open(descriptor){
  healthy();if(closing)fail('WORKSPACE_BACKEND_CLOSED');if(opened)fail('WORKSPACE_BACKEND_ALREADY_OPEN');
  const {name,version,tables,compatibleVersions,hasGlobal,layout='single',...extra}=descriptor;
  if(name!=='workspace'||version!==3||!same(compatibleVersions,[2])||!same(tables,['workspaces','environments'])||hasGlobal!==true||layout!=='single'||Object.keys(extra).length)fail('WORKSPACE_DESCRIPTOR_REFUSED');
  opened=true;let snapshot,rev,unitClosed=false,unitClosing=false,tail=Promise.resolve();
  try{const loaded=await transport.load();rev=revision(loaded.revision);snapshot=document(loaded.value);}catch(error){throw fatal(error);}
  function live(){healthy();if(unitClosed)fail('WORKSPACE_UNIT_CLOSED');}
  function enqueue(change){
   if(unitClosing)fail('WORKSPACE_UNIT_CLOSED');
   const operation=tail.then(async()=>{
    live();const next=clone(snapshot);change(next);const id=randomUUID();let answer;
    try{answer=await transport.compareAndSwap({expected_revision:rev,write_id:id,value:project(next)});
     if(answer.acknowledged!==true||revision(answer.revision)!==(BigInt(rev)+1n).toString())fail('WORKSPACE_COMMIT_ACK_INVALID');
    }catch(error){throw fatal(error);}
    // Both backend memory and native DomainImpl advance only after PG commit.
    snapshot=next;rev=answer.revision;
   });
   tail=operation.catch(()=>{});return operation;
  }
  function key(table,key){if((table!=='workspaces'&&table!=='environments')||!validId(key))fail('WORKSPACE_RECORD_KEY_INVALID');}
  unit={
   async loadAll(){live();return clone(snapshot);},
   async putRecord(table,id,value){key(table,id);const data=strictJSON(value);return enqueue(next=>{next.tables[table][id]=data;});},
   async deleteRecord(table,id){key(table,id);return enqueue(next=>{delete next.tables[table][id];});},
   async setGlobal(value){const data=strictJSON(value);return enqueue(next=>{next.global=data;});},
   async close(){unitClosing=true;await tail;unitClosed=true;},
  };
  return unit;
 }},async close(){closing=true;try{if(unit)await unit.close();}finally{closed=true;}}};
 return backend;
}
