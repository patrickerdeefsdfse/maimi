import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { EventEmitter } from 'node:events'
import { tmpdir } from 'node:os'
import { mkdirSync, mkdtempDisposableSync, readdirSync, unlinkSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { checkInstallLocation, installWarning, matchesInstallLocation } from '../shell/src/updates/per-user-install.ts'
import { installPerUser, InvalidPendingUpdateError, invalidatePendingUpdate } from '../shell/src/updates/per-user-install.ts'

const version='0.15.31'
test('preflight accepts a repairable registered directory, blocks unsafe handoff and leaves no temporary files',async t=>{
  const root=mkdtempDisposableSync(join(tmpdir(),'麦米 QA '))
  t.after(()=>root.remove())
  const dir=join(root.path,'Maimi')
  for(const name of ['Maimi.exe','Uninstall Maimi.exe','resources/app/package.json','resources/app/lib/main.js','resources/app/dsh/desktop-runtime.json']){
    const file=join(dir,name)
    mkdirSync(dirname(file),{recursive:true})
    writeFileSync(file,'QA')
  }
  const match=async p=>p===dir, enough=async()=>2*1024**3
  await checkInstallLocation(dir,match,enough)
  await assert.rejects(checkInstallLocation(dir,match,async()=>1),/可用空间/)
  await assert.rejects(checkInstallLocation('x'.repeat(181),match,enough),/过长/)
  await assert.rejects(checkInstallLocation(dir,async()=>false,enough),/登记/)
  await assert.rejects(checkInstallLocation(dir,async()=>{throw new Error('raw details')},enough),/登记/)
  unlinkSync(join(dir,'Uninstall Maimi.exe'))
  await checkInstallLocation(dir,match,enough)
  unlinkSync(join(dir,'resources/app/lib/main.js'))
  await assert.rejects(checkInstallLocation(dir,match,enough),e=>installWarning(e.message)===e.message&&e.message.includes('缺失'))
  assert.deepEqual(readdirSync(root.path),['Maimi'])
  assert.equal(installWarning('untrusted'),undefined)
})
test('compare exact registered path on Windows with Chinese names and no prefix matching',()=>{
  const text='HKCU\r\n    InstallLocation    REG_SZ    C:\\测试 用户\\Maimi\r\n'
  const path='c:\\测试 用户\\maimi'
  assert.ok(matchesInstallLocation(Buffer.from(text),path))
  const gbk=Buffer.concat([Buffer.from('InstallLocation    REG_SZ    C:\\'),Buffer.from('b2e2cad4','hex')])
  assert.ok(matchesInstallLocation(gbk,'C:\\测试'))
  assert.equal(matchesInstallLocation(Buffer.from(text),path+'2'),false)
  assert.equal(matchesInstallLocation(Buffer.from(text.replace('InstallLocation','Other')),path),false)
})
function fixture(t) {
  const dir=mkdtempDisposableSync(join(tmpdir(),'麦米 update '))
  t.after(()=>dir.remove())
  const fileName='Maimi-Setup-'+version+'-x64.exe', file=join(dir.path,fileName)
  const sha512=createHash('sha512').update('mock package').digest('base64')
  writeFileSync(file,'mock package')
  const helper={file,packageFile:null,cacheDirForPendingUpdate:dir.path,downloadedFileInfo:{fileName,sha512,isAdminRightsRequired:false}}
  return {helper,owner:{downloadedUpdateHelper:helper},sha512}
}
test('launch only the verified per-user installer and wait for spawn',async t=>{
  const {owner,helper,sha512}=fixture(t)
  const child=new EventEmitter()
  let unref=false
  child.unref=()=>{unref=true}
  const calls=[]
  await installPerUser(owner,version,sha512,(...args)=>{
    calls.push(args)
    setImmediate(()=>child.emit('spawn'))
    return child
  })
  assert.equal(unref,true)
  assert.equal(calls.length,1)
  assert.equal(calls[0][0],helper.file)
  assert.deepEqual(calls[0][1],['--updated','/S','--force-run'])
  assert.equal(calls[0][2].shell,false)
})
for (const code of ['EACCES','EPERM','UNKNOWN','ENOENT']) {
  test('do not request elevation or shell fallback after '+code,async t=>{
    const {owner,sha512}=fixture(t)
    let calls=0
    await assert.rejects(installPerUser(owner,version,sha512,()=>{
      calls++
      const child=new EventEmitter()
      const error=Object.assign(new Error('launch'),{code})
      if(code==='EPERM')throw error
      setImmediate(()=>child.emit('error',error))
      return child
    }),code==='ENOENT'?InvalidPendingUpdateError:/安装权限/)
    assert.equal(calls,1)
  })
}
test('reject requests for elevation, a different version, split packages and modified downloads',async t=>{
  const {owner,helper,sha512}=fixture(t)
  let calls=0
  const attempt=(v=version)=>installPerUser(owner,v,sha512,()=>{calls++})
  helper.downloadedFileInfo.isAdminRightsRequired=true
  await assert.rejects(attempt(),/管理员部署/)
  helper.downloadedFileInfo.isAdminRightsRequired=false
  await assert.rejects(attempt('0.15.32'),/校验失败/)
  helper.packageFile='another.7z'
  await assert.rejects(attempt(),/校验失败/)
  helper.packageFile=null
  writeFileSync(helper.file,'changed')
  await assert.rejects(attempt(),/校验失败/)
  assert.equal(calls,0)
})
test('invalidate a rejected cached update so the next download revalidates the file',()=>{
  const cache={_file:'a',_packageFile:'b',_downloadedFileInfo:{},fileInfo:{},versionInfo:{}}
  invalidatePendingUpdate({downloadedUpdateHelper:cache})
  assert.deepEqual(Object.values(cache),[null,null,null,null,null])
})
