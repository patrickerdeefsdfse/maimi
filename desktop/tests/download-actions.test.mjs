// Exercise the real file-save IPC handler, native event ordering and DSH name
// normalizer with isolated local files. No browser, network or employee data.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {stripTypeScriptTypes} from 'node:module';
import {runInNewContext} from 'node:vm';
import {EventEmitter} from 'node:events';
import * as fs from 'node:fs';
import {tmpdir} from 'node:os';
import {basename,join} from 'node:path';
import {randomUUID} from 'node:crypto';
import {setImmediate as tick} from 'node:timers/promises';
import * as paths from '../shell/src/download-leaf.ts';
import {needsSaveDialog} from '../shell/src/image-download.ts';
import {resolveDurationMs} from '../shell/src/duration-env.ts';

const load=name=>stripTypeScriptTypes(fs.readFileSync(new URL('../shell/'+name,import.meta.url),'utf8')
  .replace(/^import .*$/gm,'').replace(/^export /gm,''));
const source=load('src/file-actions.ts');
const vendor=load('vendor/file-drag.ts');
const types=new Map([['text/plain','txt'],['application/octet-stream','bin'],['application/pdf','pdf']]);
const resolveDragFileName=runInNewContext(vendor+'\nresolveDragFileName',{
  TextEncoder,mime:{getExtension:type=>types.get(type)??null,getAllExtensions:type=>new Set([types.get(type)])},
});

function fixture(t,offer) {
  const root=fs.mkdtempDisposableSync(join(tmpdir(),'maimi-save-'));
  const owner=new EventEmitter(),contents=owner.webContents=new EventEmitter(),session=new EventEmitter();
  const handlers=new Map(),urls=[];
  contents.downloadURL=url=>urls.push(url);
  let directory=root.path,owned=true;
  const install=runInNewContext(source+'\ninstallFileActions',{
    ...fs,...paths,join,URL,randomUUID,resolveDragFileName,needsSaveDialog,resolveDurationMs,
    Error,process:{env:{}},setTimeout,clearTimeout,app:{getPath:()=>directory},
    session:{defaultSession:session},ipcMain:{handle:(name,fn)=>handlers.set(name,fn)},
    DESKTOP_IPC:{fileSave:'save',clipboardImageRead:'read'},
  });
  install(()=>{assert.ok(owned,'not owner');return owner;},undefined,offer);
  t.after(()=>{owner.emit('closed');root.remove();});
  return {
    owner,urls,dir:root.path,release(){owned=false;},setDir(path){directory=path;},
    save:(name,mode='download')=>handlers.get('save')({}, {url:'blob:fixture',name,mode}),
    begin(type='text/plain',sender=contents,index=urls.length-1){
      const item=Object.assign(new EventEmitter(),{
        getURLChain:()=>[urls[index]],getMimeType:()=>type,
        setSavePath(path){this.destination=path;},getSavePath(){return this.destination||'';},
        setSaveDialogOptions(options){this.options=options;},
        finish(state){this.emit('done',{},state);},
        cancel(){this.cancelled=true;this.finish('cancelled');},
      });
      session.emit('will-download',{},item,sender);
      return item;
    },
  };
}

test('Save As preserves a normalized extension at the Windows boundary and keeps overwrite protection',async t=>{
  const f=fixture(t);
  for(const [name,type,suffix] of [
    ['数据归档.7Z','application/octet-stream','.7Z'],
    ['季度报告.xlsx','application/octet-stream','.xlsx'],
    ['报告.pdf.exe','application/octet-stream','.bin'],
    ['报告.pdf.exe','application/pdf','.pdf'],
    ['正常文件名2027.'+'a'.repeat(46),'application/x-fixture','.'+'a'.repeat(31)],
  ]){
    f.setDir('D'.repeat(205));
    const done=f.save(name,'saveAs');
    const item=f.begin(type);
    assert.equal(item.destination,undefined);
    assert.ok(item.options.defaultPath.endsWith(suffix));
    if(process.platform==='win32'&&name.startsWith('正常'))assert.equal(item.options.defaultPath,basename(item.options.defaultPath));
    assert.ok(item.options.properties.includes('showOverwriteConfirmation'));
    item.cancel();
    assert.equal((await done).status,'cancelled');
  }
});

test('an opaque download must still ask even with a common suffix',async t=>{
  const f=fixture(t);
  const done=f.save('合成表格.xlsx');
  const item=f.begin('application/octet-stream');
  assert.equal(item.destination,undefined);
  assert.equal(basename(item.options.defaultPath),'合成表格.xlsx');
  item.cancel();
  assert.equal((await done).status,'cancelled');
});

test('automatic download with too little path space switches to manual selection',async t=>{
  const f=fixture(t);
  f.setDir(join(f.dir,'X'.repeat(246)));
  const done=f.save('合成文件.txt');
  const item=f.begin();
  assert.equal(item.destination,undefined);
  assert.equal(item.options.defaultPath,'合成文件.txt');
  assert.deepEqual(fs.readdirSync(f.dir),[]);
  item.cancel();
  assert.equal((await done).status,'cancelled');
});

test('unwritable default folder offers a picker without automatic writes or another request',async t=>{
  const f=fixture(t);
  f.setDir(join(f.dir,'missing'));
  const done=f.save('我的资料.txt');
  const item=f.begin();
  assert.equal(item.destination,undefined);
  assert.equal(item.options.defaultPath,'我的资料.txt');
  assert.match(item.options.title,/其他位置/);
  assert.deepEqual(fs.readdirSync(f.dir),[]);
  item.cancel();
  assert.equal((await done).status,'cancelled');
  assert.equal(f.urls.length,1);
});

test('automatic save requires an exclusive path, owner and unique matching transfer',async t=>{
  const f=fixture(t);
  const path=join(f.dir,'同名.txt');
  fs.writeFileSync(path,'keep');
  const done=f.save('同名.txt');
  assert.ok(f.begin('text/plain',new EventEmitter()).cancelled);
  const item=f.begin();
  assert.ok(f.begin().cancelled);
  assert.equal(item.destination,join(f.dir,'同名 (1).txt'));
  assert.equal(fs.readFileSync(path,'utf8'),'keep');
  fs.writeFileSync(item.destination,'sample');
  item.finish('completed');
  assert.equal((await done).path,item.destination);
  const revoked=f.save('权限.txt');
  const second=f.begin();
  f.release();
  second.finish('completed');
  await assert.rejects(revoked,/not owner/);
});

test('user-mediated retry keeps the same original but requires a picker and never loops',async t=>{
  let allow,offers=0;
  const f=fixture(t,async(owner,message)=>{
    assert.equal(owner,f.owner);
    assert.match(message,/下载中断/);
    offers++;
    return new Promise(done=>{allow=done;});
  });
  const done=f.save('原件.txt');
  const first=f.begin();
  first.finish('interrupted');
  await tick();
  assert.equal(fs.existsSync(first.destination),false);
  assert.equal(f.urls.length,1);
  allow(true);
  await tick();
  assert.equal(f.urls.length,2);
  assert.notEqual(f.urls[0],f.urls[1]);
  assert.equal(f.urls[0].split('#')[0],f.urls[1].split('#')[0]);
  const retry=f.begin();
  assert.equal(retry.destination,undefined);
  assert.equal(basename(retry.options.defaultPath),'原件.txt');
  retry.finish('interrupted');
  await assert.rejects(done,/下载中断/);
  assert.equal(offers,1);
  assert.equal(f.urls.length,2);
});

test('a cancelled transfer never offers retry or removes a nonempty file',async t=>{
  const f=fixture(t,()=>assert.fail('unexpected retry'));
  const done=f.save('样本.txt');
  const item=f.begin();
  fs.writeFileSync(item.destination,'keep');
  f.owner.webContents.emit('did-start-navigation',{},'',false,true);
  assert.equal((await done).status,'cancelled');
  assert.ok(item.cancelled);
  assert.equal(fs.readFileSync(item.destination,'utf8'),'keep');
});

test('if a recovery prompt is unavailable, the original failure still reaches DSH',async t=>{
  const f=fixture(t,async()=>undefined);
  const done=f.save('未完成.txt');
  f.begin().finish('interrupted');
  await assert.rejects(done,/下载中断/);
  assert.equal(f.urls.length,1);
});

test('leaving the document while a retry prompt is open invalidates that action',async t=>{
  let allow;
  const f=fixture(t,()=>new Promise(done=>{allow=done;}));
  const done=f.save('原件.txt');
  f.begin().finish('interrupted');
  await tick();
  f.owner.webContents.emit('did-start-navigation',{},'',false,true);
  allow(true);
  assert.equal((await done).status,'cancelled');
  assert.equal(f.urls.length,1);
  assert.equal(f.owner.webContents.listenerCount('did-start-navigation'),0);
});
