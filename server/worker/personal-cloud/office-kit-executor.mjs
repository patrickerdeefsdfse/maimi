// Fixed entry point in the employee's isolated execution Pod. No cloud credentials are passed.
import {createRequire} from 'node:module';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {constants} from 'node:fs';
import {open, lstat, realpath, mkdtemp, mkdir, readdir, rm, rmdir, rename, unlink, copyFile, writeFile} from 'node:fs/promises';
import {basename, dirname, join, extname, resolve} from 'node:path';
import {tmpdir} from 'node:os';
import {createHash,randomUUID} from 'node:crypto';

const require=createRequire('/opt/dsh/package.json');
const load=name=>import(pathToFileURL(require.resolve(name)).href);
const limit=50*1024**2;
const sid=/^(?:session-)?[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const workspace='/workspace';
const ownerTag=id=>createHash('sha256').update(id).digest('hex').slice(0,24);
const marker='maimi-office-kit-staging-v1';
const retained='maimi-office-kit-retained-v1';
const full=()=>Object.assign(Error('Office staging is full.'),{code:'busy'});
const retentionMs=3600000;
const outputLimit=64*1024**2;

function need(condition){if(!condition)throw Error('OFFICE_INPUT_INVALID');}
function requireSource(condition){
 if(!condition)throw Object.assign(Error('Office source changed.'),{code:'source-changed'});
}
export function checkOfficeSource(info,version,maxBytes=limit){
 requireSource(info?.type==='file'&&info.version===version);
 need(Number.isSafeInteger(info.size)&&info.size>0&&Number.isSafeInteger(maxBytes));
 if(info.size>Math.min(limit,maxBytes))throw Object.assign(Error('Office source too large.'),{code:'input-too-large'});
 return info;
}
// Read only the authorized size. A growing file must not expand a readFile buffer
// beyond the native engine's input reservation before the final version check.
export async function readOfficeBytes(handle,size,signal){
 need(Number.isSafeInteger(size)&&size>0&&size<=limit);
 signal.throwIfAborted();
 const before=await handle.stat();
 requireSource(before.isFile()&&before.size===size);
 const bytes=Buffer.allocUnsafe(size);
 for(let offset=0;offset<size;){
  signal.throwIfAborted();
  const {bytesRead}=await handle.read(bytes,offset,Math.min(size-offset,256*1024),offset);
  requireSource(bytesRead>0);
  offset+=bytesRead;
 }
 signal.throwIfAborted();
 requireSource(identity(before)===identity(await handle.stat()));
 return bytes;
}
export async function prune(root){
 const expiry=Date.now()-retentionMs;
 for(const dir of await readdir(root,{withFileTypes:true})){
  if(!dir.isDirectory()||!/^out-[0-7]$/.test(dir.name))continue;
  const path=join(root,dir.name),stamp=join(path,marker);
  const info=await lstat(stamp).catch(()=>null);
  if(info?.isFile()&&info.mtimeMs<expiry)await rm(path,{recursive:true,force:true});
  if(info)continue;
  const lease=join(path,retained);
  const saved=await lstat(lease).catch(()=>null);
  if(!saved?.isFile()||saved.mtimeMs>=expiry)continue;
  const lock=join(root,'.publishing');
  try{await mkdir(lock,{mode:0o700});}
  catch(e){if(e.code==='EEXIST')continue;throw e;}
  try{
   if(await realpath(path).catch(()=>null)!==path)continue;
   const current=await lstat(lease).catch(()=>null);
   if(!current?.isFile()||current.mtimeMs>=expiry)continue;
   const remaining=await readSaved(path,Date.now());
   if(!remaining.length&&(await readdir(path)).length===1){
    await unlink(lease);await rmdir(path);
   }
  }finally{await rmdir(lock);}
 }
}
export async function reserve(root){
 for(let i=0;i<8;i++){
  const path=join(root,'out-'+i);
  try{await mkdir(path,{mode:0o700});}
  catch(error){if(error.code==='EEXIST')continue;throw error;}
  try{await writeFile(join(path,marker),'1',{flag:'wx',mode:0o600});}
  catch(error){await rm(path,{recursive:true,force:true});throw error;}
  return path;
 }
 throw full();
}
// Converted documents remain readable after the tool returns. Keep their
// exact names, with separate versions in separate directories. The legacy
// bridge validates out-0..7, so leave out-0 for transient previews/renders.
const identity=info=>[info.dev,info.ino,info.size,info.mtimeMs,info.ctimeMs].join(':');
async function contentHash(file,expected){
 const handle=await open(file,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
 try{
  const first=await handle.stat();
  need(first.isFile()&&first.size<=outputLimit&&identity(first)===identity(expected));
  const hash=createHash('sha256'),buf=Buffer.alloc(65536);
  for(let offset=0;offset<first.size;){
   const {bytesRead}=await handle.read(buf,0,Math.min(buf.length,first.size-offset),offset);
   need(bytesRead>0);hash.update(buf.subarray(0,bytesRead));offset+=bytesRead;
  }
  need(identity(await handle.stat())===identity(expected));
  return hash.digest('hex');
 }finally{await handle.close();}
}
async function readSaved(path,now){
 const handle=await open(join(path,retained),constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
 let entries;
 try{
  const stat=await handle.stat();need(stat.isFile()&&stat.size<=65536);
  entries=JSON.parse(await handle.readFile('utf8'));
 }finally{await handle.close();}
 need(Array.isArray(entries)&&entries.length<=32);
 const valid=[];
 for(const record of entries){
  need(typeof record.name==='string'&&record.name===basename(record.name)&&!['.','..',retained,marker].includes(record.name));
  const file=join(path,record.name);
  const info=await lstat(file).catch(e=>{if(e.code!=='ENOENT')throw e;});
  if(!info)continue;
  // A same-size edit can share the old timestamps on coarse-grained mounts.
  // Only retire content still matching the originally published bytes.
  if(info.isFile()&&info.nlink===1&&identity(info)===record.identity&&record.expires<=now&&
     /^[0-9a-f]{64}$/.test(record.hash)&&await contentHash(file,info).catch(()=>null)===record.hash&&
     identity(await lstat(file))===record.identity){
   await unlink(file);
  }else valid.push({...record,bytes:info.size});
 }
 return valid;
}
async function commitSaved(path,records){
 const temp=join(path,'.publishing-'+randomUUID());
 await writeFile(temp,JSON.stringify(records),{flag:'wx',mode:0o600});
 try{await rename(temp,join(path,retained));}
 finally{await unlink(temp).catch(()=>{});}
}
export async function saveConverted(root,name,result,signal,now=Date.now()){
 need(name===basename(name)&&!['.','..',retained,marker].includes(name));
 const info=await lstat(result.path);
 need(info.isFile()&&info.size===result.bytes&&info.size>0&&info.size<=outputLimit);
 signal.throwIfAborted();
 // Serialize only the short publication step, never the conversion itself.
 const lock=join(root,'.publishing');
 try{await mkdir(lock,{mode:0o700});}
 catch(error){
  if(error.code!=='EEXIST')throw error;
  const held=await lstat(lock);
  if(held.isDirectory()&&held.mtimeMs<now-300000)await rmdir(lock).catch(()=>{});
  throw full();
 }
 try{
  let vacant;
  for(let i=7;i>=1;i--){
   const path=join(root,'out-'+i);
   const occupied=await lstat(path).catch(e=>{if(e.code!=='ENOENT')throw e;});
   if(!occupied){vacant??=path;continue;}
   if(!occupied.isDirectory()||await realpath(path)!==path)continue;
   const saved=await lstat(join(path,retained)).catch(()=>null);
   if(!saved?.isFile()||await lstat(join(path,marker)).catch(()=>null))continue;
   const entries=await readSaved(path,now);
   if(entries.length>=32||entries.some(e=>e.name===name)||
      entries.reduce((n,e)=>n+e.bytes,info.size)>outputLimit)continue;
   if(await lstat(join(path,name)).catch(()=>null))continue;
   return await publish(path,entries);
  }
  if(!vacant)throw full();
  await mkdir(vacant,{mode:0o700});
  try{await commitSaved(vacant,[]);}
  catch(error){await rmdir(vacant).catch(()=>{});throw error;}
  return await publish(vacant,[]);
 }finally{await rmdir(lock);}
 async function publish(path,entries){
  const to=join(path,name);
  signal.throwIfAborted();
  await copyFile(result.path,to,constants.COPYFILE_EXCL);
  try{
   const saved=await lstat(to);need(saved.isFile()&&saved.size===info.size);
   signal.throwIfAborted();
   const hash=await contentHash(to,saved);
   signal.throwIfAborted();
   await commitSaved(path,[...entries,{name,bytes:saved.size,identity:identity(saved),hash,expires:now+retentionMs}]);
   return {...result,path:to};
  }catch(error){await unlink(to).catch(()=>{});throw error;}
 }
}
async function privateDir(p){
 await mkdir(p,{mode:0o700}).catch(error=>{if(error.code!=='EEXIST')throw error;});
 need((await lstat(p)).isDirectory()&&await realpath(p)===p);
}
async function run(job,signal){
 const {mode,session,path,version,extension,options}=job;
 need(sid.test(session)&&['renderImages','convertTo','recalculate','preview','cleanup'].includes(mode));
 const root=join(workspace,'.maimi-office-kit-'+ownerTag(session));
 if(mode==='cleanup'){
  need(typeof job.directory==='string'&&dirname(job.directory)===root&&/^out-[0-7]$/.test(basename(job.directory)));
  if(await realpath(root).catch(()=>null)===root&&await realpath(job.directory).catch(()=>null)===job.directory&&
      (await lstat(join(job.directory,marker)).catch(()=>null))?.isFile())await rm(job.directory,{recursive:true,force:true});
  return {done:true};
 }
 const inputStream=mode==='preview'&&job.fromStdin===true;
 if(inputStream)need(/^input\.(docx?|xlsx?|pptx?)$/.test(path)&&Number.isSafeInteger(job.bytes)&&job.bytes>0&&job.bytes<=limit);
 else need(typeof path==='string'&&path.startsWith(workspace+'/')&&await realpath(path)===path);
 need(extension===extname(path).slice(1).toLowerCase());
 const [{Context},{LocalFileSystem},{default:OfficeKit}]=await Promise.all([
  load('@deepseek-ai/cordis'),load('@deepseek-ai/dsh-fs-local'),load('@deepseek-ai/dsh-office-kit')]);
 const ctx=new Context();
 const scratch=await mkdtemp(join(tmpdir(),'maimi-office-engine-'));
 let output,committed=false;
 try{
  await ctx.plugin(LocalFileSystem,{cwd:workspace}).await();
  const target=inputStream?undefined:await ctx.fs.resolve(path,{cwd:workspace});
  async function check(){
   const info=await ctx.fs.stat(target,signal);
   need(ctx.fs.processPath(target)===path);
   return checkOfficeSource(info,version);
  }
  const info=inputStream?{type:'file',size:job.bytes,version}:await check();
  const source={key:JSON.stringify([session,path]),version,bytes:info.size,read:async(readSignal,maxBytes)=>{
   checkOfficeSource(info,version,maxBytes);
   if(inputStream){
    const parts=[];let total=0;
    const cancel=()=>process.stdin.destroy();
    readSignal.throwIfAborted();
    readSignal.addEventListener('abort',cancel,{once:true});
    try{
     for await(const chunk of process.stdin){readSignal.throwIfAborted();total+=chunk.length;requireSource(total<=info.size);parts.push(chunk);}
     readSignal.throwIfAborted();
    }finally{readSignal.removeEventListener('abort',cancel);}
    requireSource(total===info.size);return {bytes:Buffer.concat(parts,total),version};
   }
   await check();
   const handle=await open(path,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
   try{
    const bytes=await readOfficeBytes(handle,info.size,readSignal);
    await check();return {bytes,version};
   }finally{await handle.close();}
  }};
  await ctx.plugin(OfficeKit,{outputDirectory:join(scratch,'outputs'),timeoutMs:100000,maxInputBytes:limit,
   maxOutputBytes:64*1024**2,maxSourceBytes:limit,maxOutputStoreBytes:64*1024**2,maxConcurrentConversions:1}).await();
  await privateDir(root);await prune(root);
  if(mode==='preview'||mode==='renderImages')output=await reserve(root);
  const request={extension,source,...options};
  if(mode==='preview'){
   const result=await ctx.officeKit.convert({...request,priority:'foreground'},signal);
   need(result.pdf.byteLength>0&&result.pdf.byteLength<=32*1024**2);
   const to=join(output,'preview.pdf');await writeFile(to,result.pdf,{flag:'wx',mode:0o600});
   signal.throwIfAborted();committed=true;
   return {path:to,bytes:result.pdf.byteLength,sha256:createHash('sha256').update(result.pdf).digest('hex'),missingFonts:result.missingFonts};
  }
  if(mode==='renderImages'){
   const result=await ctx.officeKit.renderImages(request,signal);
   const images=[];
   for(const [index,image] of result.images.entries()){
    signal.throwIfAborted();const path=join(output,String(index)+'.png');
    await writeFile(path,image.png,{flag:'wx',mode:0o600});
    const {png,...metadata}=image;images.push({...metadata,path,bytes:png.byteLength,hash:createHash('sha256').update(png).digest('hex')});
   }
   signal.throwIfAborted();committed=true;return {...result,images,directory:output};
  }
  need(['pdf','docx','odt','txt','xlsx','ods','csv','pptx','odp'].includes(options.format));
  const name=basename(path,extname(path))+'.'+options.format;
  const result=await ctx.officeKit[mode]({...request,output:{owner:session,name}},signal);
  return await saveConverted(root,name,result,signal);
 }finally{
  try{if(output&&!committed)await rm(output,{recursive:true,force:true});}
  finally{try{await ctx.fiber.dispose();}finally{await rm(scratch,{recursive:true,force:true});}}
 }
}
if(process.argv[1]&&resolve(process.argv[1])===fileURLToPath(import.meta.url)){
const stop=new AbortController();
for(const signal of ['SIGTERM','SIGINT'])process.once(signal,()=>stop.abort());
const signal=AbortSignal.any([stop.signal,AbortSignal.timeout(110000)]);
try{const value=await run(JSON.parse(process.argv[2]),signal);process.stdout.write(JSON.stringify({ok:true,value}));}
catch(e){const codes=new Set(['unavailable','invalid-request','invalid-output','timeout','input-too-large','output-too-large','source-changed','busy','unsupported-format','failed']);
 process.stdout.write(JSON.stringify({ok:false,code:signal.aborted?'timeout':codes.has(e?.code)?e.code:'failed'}));process.exitCode=1;}
}
