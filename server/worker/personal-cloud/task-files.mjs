// Private, incoming-only control channel for an isolated task's ephemeral volume.
import {constants} from 'node:fs';
import {isUtf8} from 'node:buffer';
import {mkdir,open,opendir,link,unlink} from 'node:fs/promises';
import {createHash,randomUUID} from 'node:crypto';
import {pipeline} from 'node:stream/promises';
const DIR=constants.O_RDONLY|constants.O_DIRECTORY|constants.O_NOFOLLOW;
const READ=constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK;
const MAX=32*1024**2, TOTAL=128*1024**2;
// Mirror managed_output_path's reserved components. Dot entries are already hidden.
const RESERVED=new Set(['SKILLS','TEMPLATES']);
const UUID='[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}';
const sessionRx=new RegExp('^(?:session-)?'+UUID+'$');
const check=v=>{if(!v)throw Error('TASK_FILE_INVALID');};
const at=(h,key)=>'/proc/self/fd/'+h.fd+'/'+key;
const safe=s=>typeof s==='string'&&s.length<=255&&s.length>0&&!/[/\\\x00-\x1f\x7f]/.test(s)&&s!=='.'&&s!=='..';
const version=s=>[s.dev,s.ino,s.size,s.mtimeNs,s.ctimeNs].join(':');
const json=(res,val)=>{res.writeHead(200,{'Content-Type':'application/json','Cache-Control':'no-store'});res.end(JSON.stringify(val));};
async function parse(req){
 const len=Number(req.headers['content-length']);check(Number.isInteger(len)&&len>0&&len<=128*1024);
 const parts=[];let count=0;for await(const b of req){count+=b.length;check(count<=len);parts.push(b);}check(count===len);
 return JSON.parse(Buffer.concat(parts).toString('utf8'));
}
async function dir(base,parts,create=false){
 let handle=await open(base,DIR);
 try{
  for(const part of parts){
   check(safe(part));
   if(create)try{await mkdir(at(handle,part),{mode:0o700});}catch(e){if(e.code!=='EEXIST')throw e;}
   const next=await open(at(handle,part),DIR);await handle.close();handle=next;
  }
  return handle;
 }catch(e){await handle.close();throw e;}
}
function descriptors(rows){
 check(Array.isArray(rows)&&rows.length<=32);let sum=0;
 return rows.map(row=>{
  check(safe(row.name)&&/^[a-f0-9]{64}$/.test(row.sha256)&&Number.isSafeInteger(row.bytes)&&row.bytes>=0&&row.bytes<=MAX&&Array.isArray(row.aliases)&&row.aliases.length<=4);
  check((sum+=row.bytes)<=TOTAL);
  const paths=[['maimi-inputs',row.sha256,row.name]];
  for(const path of row.aliases){
   const parts=path.split('/');
   check(parts.length===10&&parts[0]===''&&parts[1]==='workspace'&&parts[2]==='.maimi-cache'&&/^cache-[a-zA-Z0-9]{6}$/.test(parts[3])&&
    parts[4]==='attachments'&&parts[5]==='v1'&&parts[6]==='files'&&parts[7]===row.sha256.slice(0,2)&&parts[8]===row.sha256&&parts[9]===row.name);
   paths.push(parts.slice(2));
  }
  return {sha256:row.sha256,bytes:row.bytes,paths};
 });
}
async function digestOpen(file,size){
 const h=createHash('sha256'),buf=Buffer.alloc(65536);
 let total=0;while(total<=size){const {bytesRead}=await file.read(buf,0,Math.min(buf.length,size+1-total),total);if(!bytesRead)break;total+=bytesRead;check(total<=size);h.update(buf.subarray(0,bytesRead));}
 check(total===size);return h.digest('hex');
}
async function materialize(root,parts,data){
 const parent=await dir(root,parts.slice(0,-1),true),name=parts.at(-1),tmp='.import-'+randomUUID();
 let created=false;
 try{
  let h=await open(at(parent,tmp),'wx',0o600);created=true;
  try{await h.writeFile(data);}finally{await h.close();}
  try{await link(at(parent,tmp),at(parent,name));}
  catch(e){
   if(e.code!=='EEXIST')throw e;
   h=await open(at(parent,name),READ);try{const s=await h.stat();check(s.isFile()&&s.nlink===1&&s.size===data.length&&await digestOpen(h,s.size)===createHash('sha256').update(data).digest('hex'));}finally{await h.close();}
  }
 }finally{if(created)await unlink(at(parent,tmp)).catch(()=>{});await parent.close();}
}
export function taskFileService({root='/workspace',busy,identity}){
 let session=null,inputs=null,signature=null,output=null,outIdentity=null,active=false;
 let revision=0,lastWarning='',probe=null;
 const imported=new Set(),ack=new Map(),offered=new Map();
 async function outDir(){
  const h=await dir(root,output.split('/').slice(2));
  try{const s=await h.stat({bigint:true});check(s.dev+':'+s.ino===outIdentity);return h;}catch(e){await h.close();throw e;}
 }
 function report(skipped){
  const summary=skipped?JSON.stringify(skipped):'';
  if(summary&&summary!==lastWarning)console.warn('TASK_OUTPUT_SKIPPED',summary);
  lastWarning=summary;
 }
 // Probe never replaces the active read/ack batch. Only deterministic exclusions
 // can be ignored for idle release. Any incomplete scan keeps the volume alive.
 async function list(probing=false){
  const reply={files:[]};
  if(!output)return reply;
  let total=0;
  function skip(reason){
   const skipped=reply.skipped??={};
   skipped[reason]=(skipped[reason]??0)+1;
  }
  async function visit(parent,e,name,rel,depth){
   if(e.isDirectory()){
    if(depth>=4){skip('depth');return;}
    const child=await open(at(parent,name),DIR);
    try{return await walk(child,rel+'/',depth+1);}finally{await child.close();}
   }
   if(!e.isFile()){skip('unsupported');return;}
   const f=await open(at(parent,name),READ);
   try{
    const s=await f.stat({bigint:true});
    check(s.isFile()&&s.nlink>0n);
    if(s.nlink>1n){skip('linked');return;}
    if(s.size>BigInt(MAX)){skip('oversize');return;}
    const v=version(s),path=output+'/'+rel;
    if(ack.get(path)===v)return;
    const bytes=Number(s.size);
    if(probing||reply.files.length>=32||total+bytes>TOTAL){reply.more=true;return true;}
    const known=offered.get(path);
    const hash=known?.version===v?known.sha256:await digestOpen(f,bytes);
    check(version(await f.stat({bigint:true}))===v);
    reply.files.push({path,name,bytes,version:v,sha256:hash});total+=bytes;
   }finally{await f.close();}
  }
  async function walk(parent,prefix,depth){
   const stamp=version(await parent.stat({bigint:true}));
   // Stream entries instead of counting already delivered or excluded paths
   // towards a fixed scan ceiling. Stop at the first pending next-batch file.
   for await(const e of await opendir('/proc/self/fd/'+parent.fd,{encoding:'buffer'})){
    if(!isUtf8(e.name)){skip('name');continue;}
    const name=e.name.toString();
    if(name.startsWith('.'))continue;
    if(!safe(name)||RESERVED.has(name.toUpperCase())){skip('name');continue;}
    try{if(await visit(parent,e,name,prefix+name,depth))return true;}
    catch{reply.pending=true;if(probing)return true;}
   }
   if(stamp!==version(await parent.stat({bigint:true})))reply.pending=true;
  }
  const h=await outDir();try{await walk(h,'',0);}finally{await h.close();}
  return reply;
 }
 async function fulfilled(){
  if(active||busy())return false;
  if(!session)return true;
  if(!probe){
   const start=revision;
   probe=list(true).then(reply=>{
    if(reply.more||reply.pending||active||busy()||revision!==start)return false;
    report(reply.skipped);
    return true;
   }).catch(()=>false).finally(()=>{probe=null;});
  }
  return probe;
 }
 async function handle(req,res){
  check(!active);active=true;revision++;
  try{
   const op=req.headers['x-maimi-file-operation'],sid=req.headers['x-maimi-file-session'];check(sessionRx.test(sid||'')&&(!session||session===sid));
   check(req.headers['x-maimi-file-generation']===String(identity));
   if(op==='prepare'){
    const m=await parse(req),rows=descriptors(m.inputs),sig=JSON.stringify(rows);
    check(!signature||signature===sig);
    if(m.output_directory!==null){
     const prefix='/workspace/maimi-outputs/'+sid.replace(/^session-/,'')+'-';
     check(typeof m.output_directory==='string'&&m.output_directory.startsWith(prefix)&&new RegExp('^'+UUID+'$').test(m.output_directory.slice(prefix.length)));
     check(!output||output===m.output_directory);
     if(!output){const h=await dir(root,m.output_directory.split('/').slice(2),true);
      try{const s=await h.stat({bigint:true});outIdentity=s.dev+':'+s.ino;output=m.output_directory;}finally{await h.close();}}
    }
    session=sid;signature=sig;inputs=rows;return json(res,{missing:rows.map((_,i)=>i).filter(i=>!imported.has(i))});
   }
   check(session===sid);
   if(op==='put'){
    const index=Number(req.headers['x-maimi-file-index']);check(Number.isInteger(index)&&index>=0&&index<inputs.length);
    const row=inputs[index];check(req.headers['content-length']===String(row.bytes));const chunks=[];let n=0;
    for await(const b of req){n+=b.length;check(n<=row.bytes);chunks.push(b);}
    const data=Buffer.concat(chunks,n);check(n===row.bytes&&createHash('sha256').update(data).digest('hex')===row.sha256);
    for(const parts of row.paths)await materialize(root,parts,data);
    imported.add(index);return json(res,{saved:true});
   }
   if(op==='list'){
    await parse(req);
    if(busy())return json(res,{running:true});
    const reply=await list();
    if(busy())return json(res,{running:true});
    offered.clear();for(const row of reply.files)offered.set(row.path,row);
    report(reply.skipped);
    return json(res,reply);
   }
   const descriptor=await parse(req),row=offered.get(descriptor.path);
   check(row&&row.version===descriptor.version&&row.sha256===descriptor.sha256);
   if(op==='ack'){ack.set(row.path,row.version);return json(res,{saved:true});}
   check(op==='read');const top=await outDir();let parent=top,h;
   try{
    const ps=row.path.slice(output.length+1).split('/');
    for(const part of ps.slice(0,-1)){const next=await open(at(parent,part),DIR);if(parent!==top)await parent.close();parent=next;}
    h=await open(at(parent,ps.at(-1)),READ);const s=await h.stat({bigint:true});check(s.isFile()&&s.nlink===1n&&version(s)===row.version);
    res.writeHead(200,{'Content-Type':'application/octet-stream','Content-Length':row.bytes,'Cache-Control':'no-store'});
    if(row.bytes)await pipeline(h.createReadStream({autoClose:false,start:0,end:row.bytes-1}),res);else res.end();
   }finally{await h?.close();if(parent!==top)await parent.close();await top.close();}
  }finally{active=false;}
 }
 return {handle,fulfilled};
}
