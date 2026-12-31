// DSH 0.4 upgrades the workspace registry and appends events unreadable by
// 0.3. Never let the two runtimes point at the same writable history tree.
import {constants,createReadStream} from 'node:fs';
import {lstat,mkdir,mkdtemp,readFile,copyFile,readdir,rename,rm,statfs,writeFile} from 'node:fs/promises';
import {createHash,randomUUID} from 'node:crypto';
import path from 'node:path';

const epoch='history-v3';
const marker='.maimi-history-epoch';
const workspace=path.join('storages','workspace.json');
const resume=path.join('storages','session_auto_resume.json');
const schedule=path.join('storages','schedule.json');
const attachments=path.join('attachments','v1');
const db=path.join('sessions','.segments','sessions.sqlite');
const fail=()=>{throw Error('DESKTOP_HISTORY_MIGRATION_INCOMPLETE');};
async function stat(file){
 const item=await lstat(file,{bigint:true}).catch(e=>{if(e.code!=='ENOENT')throw e;});
 if(item?.isSymbolicLink())fail();
 return item;
}
async function fileHash(file,signal){
 const digest=createHash('sha256');
 for await(const chunk of createReadStream(file,{signal,flags:constants.O_RDONLY|(constants.O_NOFOLLOW||0)}))
  digest.update(chunk);
 return digest.digest('hex');
}
async function registry(file){
 const item=await stat(file);
 if(!item)return;
 if(!item.isFile()||item.size>64n*1024n*1024n)fail();
 const data=JSON.parse(await readFile(file,'utf8'));
 if(data?.unit?.name!=='workspace'||![2,3].includes(data.unit.version)||
    !data.tables?.workspaces||typeof data.tables.workspaces!=='object')fail();
 return data.unit.version;
}
// Schedule v3 reads the native v1/v2 envelope. Keep all delivery state and
// task IDs byte-for-byte. Never reconstruct a task via create/activate calls.
async function checkSchedule(file){
 const item=await stat(file);
 if(!item?.isFile()||item.size>64n*1024n*1024n)fail();
 const data=JSON.parse(await readFile(file,'utf8')),tasks=data?.tables?.tasks;
 if(data?.unit?.name!=='schedule'||![1,2,3].includes(data.unit.version)||
    !tasks||typeof tasks!=='object'||Array.isArray(tasks))fail();
 for(const [id,task] of Object.entries(tasks)){
  const record=task?.record;
  if(!record||record.id!==id||!['active','paused','ended','inactive',undefined].includes(task.status))fail();
  if((task.status??'active')!=='active'||!['at','after'].includes(record.kind))continue;
  // An older interrupted delivery or an active one-shot already receipted
  // for the same instant cannot safely be armed on the new branch.
  if(task.pendingDelivery!==undefined||task.lastDelivery?.scheduledAt===record.scheduledAt||
     task.deliveryHistory?.records?.some(row=>row.scheduledAt===record.scheduledAt))
   throw Error('DESKTOP_SCHEDULE_REVIEW_REQUIRED');
 }
}
// Copy only persistence data. Do not duplicate credentials, runtime caches,
// shell grants, skill files or arbitrary files in the account home.
async function inventory(home,signal){
 const items=new Map();
 async function visit(relative){
  signal?.throwIfAborted();
  const full=path.join(home,relative),s=await stat(full);
  if(!s)return;
  if(!s.isFile()&&!s.isDirectory())fail();
  if(relative.endsWith('.sqlite-journal'))fail();
  items.set(relative,{dir:s.isDirectory(),size:s.size,stamp:[s.dev,s.ino,s.size,s.mtimeNs,s.ctimeNs].join(':')});
  if(s.isDirectory()){
   for(const name of await readdir(full)){
    // A closed database recreates its shared-memory index from the WAL.
    if(relative===path.join('sessions','.segments')&&
       ['sessions.sqlite-shm','sessions.sqlite.session-locks'].includes(name))continue;
    await visit(path.join(relative,name));
   }
  }
 }
 for(const name of ['storages','attachments']){
  const parent=await stat(path.join(home,name));
  if(parent&&!parent.isDirectory())fail();
 }
 await visit(workspace);
 await visit(resume);
 await visit(schedule);
 await visit('sessions');
 await visit(attachments);
 if(items.get('sessions')?.dir===false||items.get(workspace)?.dir||items.get(resume)?.dir||items.get(schedule)?.dir||
    items.get(attachments)?.dir===false||(items.has(db+'-wal')&&!items.has(db)))fail();
 return items;
}

async function validateDatabase(file){
 const {DatabaseSync}=await import('node:sqlite');
 // Only open the private snapshot. Even opening a live DB read-only may
 // change WAL bookkeeping, which must not touch the old installation.
 const connection=new DatabaseSync(file,{readOnly:true});
 try{
  const checks=connection.prepare('PRAGMA quick_check(1)').all();
  if(checks.length!==1||checks[0].quick_check!=='ok')fail();
 }finally{connection.close();}
}

// DSH 0.3 and 0.4 use an unversioned, strict {id,database} route per
// Session. "database" is the absolute path used for an identity comparison.
// Never follow a path from a route. Resolve both allowed locations ourselves.
async function replaceMetadata(file,before,after){
 const tmp=path.join(path.dirname(file),'.maimi-'+randomUUID()+'.tmp');
 await writeFile(tmp,after,{flag:'wx',mode:0o600,flush:true});
 try{
  if(!(await stat(file))?.isFile()||!(await readFile(file)).equals(before))fail();
  await rename(tmp,file);
 }catch(error){
  await rm(tmp,{force:true}).catch(()=>{});
  throw error;
 }
}

// A Windows route written with different casing can describe the same SQLite
// file. Never accept relative paths, aliases or case folding alone as proof.
async function matchesDatabase(value,expected){
 if(value===expected)return true;
 if(process.platform!=='win32'||typeof value!=='string'||value.length!==expected.length||
    !/^[a-z]:\\/i.test(expected)||value.toLowerCase()!==expected.toLowerCase())return false;
 const [left,right]=await Promise.all([stat(expected),stat(value)]);
 return left?.isFile()&&right?.isFile()&&left.nlink===1n&&right.nlink===1n&&
        left.ino!==0n&&left.dev===right.dev&&left.ino===right.ino;
}

async function rebindRoutes(root,home,target,signal){
 const folder=path.dirname(path.join(root,db));
 const directory=await stat(folder);
 if(!directory)return;
 if(!directory.isDirectory())fail();
 const names=(await readdir(folder)).filter(name=>/\.json$/i.test(name));
 if(!names.length)return;
 const database=path.join(root,db);
 for(const suffix of ['','-wal','-shm','-journal']){
  const item=await stat(database+suffix);
  if(!item){if(!suffix)fail();continue;}
  if(!item.isFile()||item.nlink!==1n||suffix==='-journal')fail();
 }
 const source=path.resolve(home,db),destination=path.resolve(target,db);
 const {DatabaseSync}=await import('node:sqlite');
 const connection=new DatabaseSync(database,{readOnly:true});
 const pending=[];
 try{
  connection.exec('PRAGMA trusted_schema=OFF');
  const version=connection.prepare('PRAGMA user_version').get().user_version;
  const table=version===1?'traces':'sessions';
  if(connection.prepare('PRAGMA application_id').get().application_id!==1146310723||
     ![1,2,3].includes(version)||
     !connection.prepare("SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?").get(table))fail();
  // DSH's own 1->2 migration maps trace_uuid to session_id.
  const query=connection.prepare(version===1?'SELECT header FROM traces WHERE trace_uuid=?':
    'SELECT header FROM sessions WHERE session_id=?');
  for(const name of names){
   signal?.throwIfAborted();
   const file=path.join(folder,name),item=await stat(file);
   if(!/^[0-9a-f]{64}\.json$/.test(name)||!item?.isFile()||item.nlink!==1n||item.size>65536n)fail();
   const bytes=await readFile(file);
   let route;
   try{route=JSON.parse(bytes.toString('utf8'));}catch{fail();}
   if(!route||Object.keys(route).length!==2||typeof route.id!=='string'||!route.id||
      name!==createHash('sha256').update(route.id).digest('hex')+'.json'||
      (!await matchesDatabase(route.database,source)&&
       !(root===target&&await matchesDatabase(route.database,destination))))fail();
   const row=query.get(route.id);
   let header;
   try{header=JSON.parse(row?.header);}catch{fail();}
   if(header?.id!==route.id)fail();
   if(route.database!==destination)pending.push({file,bytes,id:route.id});
  }
 }finally{connection.close();}
 // All references must check out before repairing an existing test profile.
 // A partially completed pass can be repeated: both verified destinations
 // are accepted on that branch, and the epoch stamp is always written last.
 for(const {file,bytes,id} of pending){
  signal?.throwIfAborted();
  await replaceMetadata(file,bytes,JSON.stringify({id,database:destination})+'\n');
 }
}

// Keep native errors, database paths and user data out of the login page.
export function historyIssue(error){
 if(error?.message==='DESKTOP_SCHEDULE_REVIEW_REQUIRED')return 'history-schedule';
 if(error?.message==='DESKTOP_HISTORY_SPACE_REQUIRED'||['ENOSPC','EDQUOT'].includes(error?.code))return 'history-space';
 if(['EACCES','EBUSY','EPERM','EROFS'].includes(error?.code))return 'history-access';
 return 'history-check';
}

export async function prepareHistoryEpoch(home,signal){
 signal?.throwIfAborted();
 if(!path.isAbsolute(home)||!(await stat(home))?.isDirectory())fail();
 const target=path.join(home,epoch);
 const account=path.basename(home);
 const present=await stat(target);
 if(present){
  if(!present.isDirectory())fail();
  const proof=path.join(target,marker),info=await stat(proof);
  if(!info?.isFile()||info.size>4096n)fail();
  const prior=await readFile(proof);
  const meta=JSON.parse(prior.toString('utf8'));
  if(meta.schema!==1||meta.account!==account||(meta.routeVersion!==undefined&&meta.routeVersion!==1))fail();
  for(const name of ['storages','sessions',path.join('sessions','.segments'),'attachments',attachments]){
   const entry=await stat(path.join(target,name));
   if(entry&&!entry.isDirectory())fail();
  }
  if(meta.workspace&&!(await registry(path.join(target,workspace))))fail();
  if(meta.db&&!(await stat(path.join(target,db)))?.isFile())fail();
  if(meta.attachments&&!(await stat(path.join(target,attachments)))?.isDirectory())fail();
  // Never import a stale schedule again, including after task deletion.
  // A pre-release snapshot without a schedule marker must not silently
  // strand a legacy task file or merge two independently edited stores.
  const current=await stat(path.join(target,schedule));
  if((current&&!current.isFile())||(meta.schedule&&!current))fail();
  if(meta.schedule===undefined){
   const source=await stat(path.join(home,'storages'));
   if(source&&await stat(path.join(home,schedule)))throw Error('DESKTOP_SCHEDULE_REVIEW_REQUIRED');
  }
  if(meta.routeVersion===undefined){
   await rebindRoutes(target,home,target,signal);
   signal?.throwIfAborted();
   await replaceMetadata(proof,prior,JSON.stringify({...meta,routeVersion:1}));
  }
  return target;
 }
 const before=await inventory(home,signal);
 const version=await registry(path.join(home,workspace));
 if(before.has(schedule))await checkSchedule(path.join(home,schedule));
 const total=[...before.values()].reduce((n,f)=>n+(f.dir?0n:f.size),0n);
 const disk=await statfs(home,{bigint:true});
 if(disk.bavail*disk.bsize<total+16n*1024n*1024n)throw Error('DESKTOP_HISTORY_SPACE_REQUIRED');
 const staging=await mkdtemp(path.join(home,'.pending-history-v3-'));
 try{
  for(const [rel,item] of before){
   signal?.throwIfAborted();
   const source=path.join(home,rel),dest=path.join(staging,rel);
   await mkdir(item.dir?dest:path.dirname(dest),{recursive:true,mode:0o700});
   if(item.dir)continue;
   await copyFile(source,dest,constants.COPYFILE_EXCL);
   if(await fileHash(source,signal)!==await fileHash(dest,signal))fail();
  }
  if(version!==await registry(path.join(staging,workspace)))fail();
  if(before.has(schedule))await checkSchedule(path.join(staging,schedule));
  if(before.has(db))await validateDatabase(path.join(staging,db));
  await rebindRoutes(staging,home,target,signal);
  const after=await inventory(home,signal);
  if(before.size!==after.size||[...before].some(([p,s])=>after.get(p)?.stamp!==s.stamp))fail();
  await writeFile(path.join(staging,marker),JSON.stringify({
   schema:1,routeVersion:1,account,workspace:!!version,db:before.has(db),attachments:before.has(attachments),schedule:before.has(schedule),
  }),{flag:'wx',mode:0o600});
  signal?.throwIfAborted();
  await rename(staging,target);
  return target;
 }catch(e){
  // Only the unpublished, uniquely created staging directory is ours.
  await rm(staging,{recursive:true,force:true}).catch(()=>{});
  throw e;
 }
}
