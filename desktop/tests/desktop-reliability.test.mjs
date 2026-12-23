import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, readFile, writeFile, mkdir, readdir, rm, symlink } from 'node:fs/promises'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { createHash } from 'node:crypto'
import { registerHooks } from 'node:module'
import { imageSource, matchesImageType, needsSaveDialog, imageAddress } from '../shell/src/image-download.ts'
import { isLocalAddress } from '../shell/src/address-policy.ts'
import { saveClosePreference, readClosePreference } from '../shell/src/close-preference.ts'
import { serveWebDocument } from '../shell/src/web-document.ts'
import { employeeFailureText } from '../shell/src/company-chat-failures.ts'
import { localAdvice } from '../shell/maimi/company-model-advice.mjs'
import { createCompletionGuard } from '../shell/maimi/company-model-response.mjs'

const dir = async t => {
  const root = await mkdtemp(join(tmpdir(),'maimi-shell-'))
  t.after(()=>rm(root,{recursive:true,force:true}))
  return root
}

test('six bridge instructions are projected from the local dictionary',()=>{
  assert.equal(Object.keys(localAdvice).length,6)
  for (const [code,message] of Object.entries(localAdvice)) {
    assert.equal(employeeFailureText('403: '+JSON.stringify({error:{code,message}})),message)
    assert.equal(employeeFailureText('500: '+JSON.stringify({code,message:'unrelated'})),message)
  }
})

test('EOF flushes incomplete SSE tail lines and rejects reasoning-only or empty streams',()=>{
  const frame=delta=>'data: '+JSON.stringify({choices:[{delta}]})
  for (const end of ['', '\n','\r\n','\r','\n\n','\r\n\r\n']) {
    for (const text of ['',': wait',frame({reasoning_content:'思考'}),frame({content:' '})]) {
      const guard=createCompletionGuard(true)
      for(const b of Buffer.from(text+end))guard(Uint8Array.of(b))
      assert.equal(guard(),null)
    }
    for (const delta of [{content:[{text:'回复'}]}, {refusal:'回复'}]) {
      const guard=createCompletionGuard(true)
      let out=''
      for(const b of Buffer.from(frame(delta)+end))out+=guard(Uint8Array.of(b))
      out+=guard()
      assert.equal(JSON.parse(out.slice(6)).choices[0].delta.content,'回复')
      assert.match(out,/(?:\r\n\r\n|\n\n|\r\r)$/)
    }
  }
  const success=createCompletionGuard(true)
  success(Buffer.from(frame({content:'正常正文'})+'\n\n'))
  assert.equal(success(),'')
})

test('saved preference recovers after empty writes, CRLF and external removal',async t=>{
  const tmp=await dir(t), path=join(tmp,'exit-on-close-v1')
  for(const raw of ['', 'broken marker', 'exit\r\n']) {
    await writeFile(path,raw)
    assert.equal(await readClosePreference(path),raw.trim()==='exit')
    await saveClosePreference(path,true)
    assert.equal(await readFile(path,'utf8'),'exit')
    assert.equal(await readClosePreference(path),true)
    await saveClosePreference(path,false)
    await saveClosePreference(path,false)
    assert.deepEqual(await readdir(tmp),[])
  }
  await mkdir(path)
  await assert.rejects(saveClosePreference(path,true))
  await assert.rejects(saveClosePreference(path,false))
  await rm(path,{recursive:true})
  const target=join(tmp,'target')
  await mkdir(target)
  await symlink(target,path,'junction')
  await assert.rejects(saveClosePreference(path,true))
  await assert.rejects(saveClosePreference(path,false))
  assert.equal(await readClosePreference(path),false)
})

test('application permissions are restricted to the primary document and audio',async t=>{
  const hooks=registerHooks({
    resolve(id,ctx,next) {
      if(id!=='electron')return next(id,ctx)
      return {url:'data:text/javascript,export const systemPreferences={getMediaAccessStatus:()=>"granted",askForMediaAccess:async()=>true}',shortCircuit:true}
    }
  })
  t.after(()=>hooks.deregister())
  const {installMicrophonePermissions}=await import('../shell/src/microphone-permissions.ts')
  const handlers={},session={},app='dsh-app://app/'
  for(const key of ['PermissionCheck','PermissionRequest','DevicePermission','DisplayMediaRequest']) {
    session['set'+key+'Handler']=fn=>{handlers[key]=fn}
  }
  const owner={getURL:()=>app,isDestroyed:()=>false}
  installMicrophonePermissions(session,()=>owner)
  for (const [p,allowed] of [['media',true],['fullscreen',true],['clipboard-sanitized-write',true],
    ['notifications',false],['geolocation',false],['unknown',false],['clipboard-read',false]]) {
    const details={requestingUrl:app,isMainFrame:true,mediaType:'audio',mediaTypes:['audio']}
    const request=(ctx,options)=>new Promise(resolve=>handlers.PermissionRequest(ctx,p,resolve,options))
    assert.equal(handlers.PermissionCheck(owner,p,app,details),allowed)
    assert.equal(await request(owner,details),allowed)
    assert.equal(await request({...owner},details),false)
    assert.equal(await request(owner,{...details,isMainFrame:false}),false)
    assert.equal(await request(owner,{...details,requestingUrl:'dsh-app://shell/'}),false)
    if(p==='media') assert.equal(await request(owner,{...details,mediaTypes:['audio','video']}),false)
  }
  assert.equal(handlers.DevicePermission({}),false)
  assert.deepEqual(await new Promise(resolve=>handlers.DisplayMediaRequest({},resolve)),{})
})

test('static document policy allows the launch script and only the configured local host',async t=>{
  const root=await dir(t)
  await writeFile(join(root,'index.html'),'<head></head>')
  await mkdir(join(root,'assets'))
  const read=path=>serveWebDocument(new Request('dsh-app://app/'+path),root,'http://127.0.0.1:13014/')
  const response=await read('')
  const html=await response.text()
  const script=/<script>(.*?)<\/script>/.exec(html)[1]
  const policy=response.headers.get('content-security-policy')
  assert.ok(policy.includes("'sha256-"+createHash('sha256').update(script).digest('base64')+"'"))
  // DSH initializes its expression evaluator with new Function before React mounts.
  const scriptPolicy=policy.split(';').map(item=>item.trim()).find(item=>item.startsWith('script-src '))
  assert.match(scriptPolicy,/^script-src 'self' 'sha256-[A-Za-z0-9+/=]+' 'unsafe-eval'$/)
  const bootScripts=['window.mockModuleLoader = {}','window.mockBoot = {}']
  const startup=await serveWebDocument(new Request('dsh-app://app/'),root,'http://127.0.0.1:13014/',[
    ...bootScripts.map(text=>({kind:'script',text})),{kind:'script',text:bootScripts[0]},
    {kind:'html',text:'body'},null,{kind:'global',name:'mock',text:'global'},
  ])
  const startupPolicy=startup.headers.get('content-security-policy')
  const expected=[script,...bootScripts].map(text=>"'sha256-"+createHash('sha256').update(text).digest('base64')+"'")
  assert.ok(startupPolicy.includes("script-src 'self' "+expected.join(' ')+" 'unsafe-eval';"))
  assert.ok(policy.includes('ws://127.0.0.1:13014'))
  assert.equal(response.headers.get('x-content-type-options'),'nosniff')
  assert.ok([403,404].includes((await read('assets')).status))
  assert.equal((await read('%00')).status,400)
})

test('clipboard validation and save confirmation use local decisions without network traffic',()=>{
  for(const url of ['http://example.org','https://localhost','https://10.0.0.1'])assert.throws(()=>imageSource(url))
  assert.equal(imageSource('https://example.org/test.png').protocol,'https:')
  for(const host of ['localhost.','guest.localhost','127.0.0.1','0.0.0.0','[::1]','[::]','[::ffff:7f00:1]'])assert.equal(isLocalAddress(host),true)
  assert.equal(isLocalAddress('portal.example.org'),false)
  const address={address:'1.1.1.1',family:4}
  assert.equal(imageAddress([address]),address)
  assert.throws(()=>imageAddress([address,{address:'192.168.1.1',family:4}]))
  assert.throws(()=>imageAddress([{address:'fd00::1',family:6}]))
  const png=Buffer.from('89504e470d0a1a0a','hex')
  assert.equal(matchesImageType(png,'image/png'),true)
  assert.equal(matchesImageType(png,'image/jpeg'),false)
  for(const name of ['sample.exe','sample.lnk','sample.cmd','report.ps1','unknown'])assert.equal(needsSaveDialog(name),true)
  for(const name of ['图片.png','季度报表.XLSX','文档.pdf'])assert.equal(needsSaveDialog(name),false)
})
