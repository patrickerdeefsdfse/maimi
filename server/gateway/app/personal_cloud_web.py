"""Browser entry for the employee's existing native cloud Host and data."""
import base64
from html.parser import HTMLParser
import os
import hashlib
import hmac
import json
import re
import secrets
import httpx
from fastapi import APIRouter, Request, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from .method_routes import method_routes
from . import web_login_entry
from .portal_assets import version_links
from . import personal_cloud as cloud
from . import iam_oauth as iam
from .personal_cloud_images import router as image_router
from .personal_cloud_files import router as file_router, FILES_SCRIPT, PREVIOUS_FILES_SCRIPT
from .personal_cloud_preview import render as render_preview
from . import web_idle

WEB_SCRIPTS = {'entry_script': "const status = document.getElementById('state');\nconst login = document.getElementById('login');\nconst retry = document.getElementById('retry');\nconst loginURL = '/v1/iam/login?return_to=%2Fmaimi%2Fweb%2F';\nconst attemptKey = 'megmeet.web.iam-attempt.v1';\nlet active = false;\n\nfunction forgetAttempt() {\n  try { sessionStorage.removeItem(attemptKey); } catch {}\n}\n\nfunction requireLogin() {\n  login.hidden = false;\n  status.textContent = '请通过公司 IAM 登录，已登录的账号将尝试自动进入。';\n  if (document.body.dataset.autoLogin !== 'true') return;\n  // Remember one navigation in this tab. Failed callbacks, blocked cookies,\n  // or storage failures must not send the browser through a redirect loop.\n  try {\n    const raw = sessionStorage.getItem(attemptKey);\n    const attempted = raw === null ? NaN : Number(raw);\n    const now = Date.now();\n    if (Number.isFinite(attempted) && (attempted > now || now - attempted < 120000)) return;\n    sessionStorage.setItem(attemptKey, String(now));\n    if (sessionStorage.getItem(attemptKey) !== String(now)) return;\n  } catch { return; }\n  status.textContent = '正在通过公司 IAM 确认登录…';\n  location.replace(loginURL);\n}\n\nlogin.onclick = () => { forgetAttempt(); };\n\nasync function enter() {\n  if (active) return;\n  active = true;\n  retry.hidden = true;\n  login.hidden = true;\n  const until = Date.now() + 120000;\n  try {\n    // /open performs the same IAM validation and reuses a ready Host directly.\n    while (Date.now() < until) {\n      status.textContent = '正在连接个人云端工作区…';\n      const response = await fetch('/v1/personal-cloud/open', {\n        method: 'POST', headers: {'Content-Type': 'application/json'},\n        body: '{}', credentials: 'same-origin', cache: 'no-store', signal: AbortSignal.timeout(15000),\n      });\n      if (response.status === 401) { requireLogin(); return; }\n      if (response.status === 403) {\n        status.textContent = '当前账号暂时无法使用麦米，请联系管理员确认授权。';\n        return;\n      }\n      if (response.status === 202) {\n        const value = await response.json();\n        if (value.status === 'starting' && value.phase === 'preparing') {\n          status.textContent = '正在准备云端工作区，请稍候…';\n          await new Promise(resolve => setTimeout(resolve, 1000));\n        } else if (value.status === 'queued' && Number.isInteger(value.position)\n            && value.position >= 1) {\n          status.textContent = '云端工作区正在排队（第 ' + value.position + ' 位），空闲后会自动进入。';\n          await new Promise(resolve => setTimeout(resolve, 5000));\n        } else { throw Error(); }\n        continue;\n      }\n      if (!response.ok) throw Error();\n      forgetAttempt();\n      location.replace('/maimi/web/chat');\n      return;\n    }\n    status.textContent = '本次等待已结束。你的登录仍保留，可点击重新连接。';\n    retry.hidden = false;\n  } catch {\n    status.textContent = '暂时无法连接云端，请稍后重试。';\n    retry.hidden = false;\n  } finally { active = false; }\n}\n\nretry.onclick = enter;\nif (new URLSearchParams(location.search).get('idle') === '1') {\n  status.textContent = '云端工作区已释放。点击继续，重新进入你的聊天和文件。';\n  retry.textContent = '继续使用';\n  retry.hidden = false;\n} else { void enter(); }\n", 'upload_script': "(()=>{\n'use strict';\nconst uploadPath='/api/session/uploadFileBinary',maximumBytes=32*1024*1024;\nfunction abortIfNeeded(signal){if(signal?.aborted)throw signal.reason??new DOMException('The operation was aborted.','AbortError');}\nfunction cancelReader(reader,reason){try{void reader.cancel(reason).catch(()=>{});}catch{}}\nasync function collectBody(body,signal){\n  abortIfNeeded(signal);\n  if(body instanceof Blob){\n    if(body.size>maximumBytes)throw new Error('文件超过32 MiB上传限制。');\n    return body;\n  }\n  if(!(body instanceof ReadableStream))throw new TypeError('不支持的上传文件类型。');\n  const reader=body.getReader(),parts=[];let size=0,completed=false;\n  const onAbort=()=>cancelReader(reader,signal?.reason);\n  signal?.addEventListener('abort',onAbort,{once:true});\n  try{\n    while(true){\n      abortIfNeeded(signal);\n      const item=await reader.read();\n      abortIfNeeded(signal);\n      if(item.done){completed=true;break;}\n      if(!(item.value instanceof Uint8Array))throw new TypeError('上传文件流包含无效内容。');\n      size+=item.value.byteLength;\n      if(size>maximumBytes)throw new Error('文件超过32 MiB上传限制。');\n      // Copy now: a producer may reuse and mutate a chunk after enqueueing it.\n      parts.push(item.value.slice());\n    }\n    return new Blob(parts,{type:'application/octet-stream'});\n  }finally{\n    signal?.removeEventListener('abort',onAbort);\n    if(!completed)cancelReader(reader);\n    try{reader.releaseLock();}catch{}\n  }\n}\nglobalThis.__DSH_FILE_UPLOAD__={fetch:async(input,init={})=>{\n  // DSH 0.1.7 sends document-relative upload routes; honor the same base as its assets.\n  const url=new URL(input,document.baseURI);\n  if(url.origin!==location.origin||url.protocol!=='https:'||(url.port!==''&&url.port!=='443')||url.username||url.password||url.pathname!==uploadPath||url.hash||(init.method??'GET').toUpperCase()!=='POST')throw new Error('文件上传必须通过本站HTTPS 443入口。');\n  const headers=new Headers(init.headers);\n  if(headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/octet-stream')throw new TypeError('文件上传格式无效。');\n  const body=await collectBody(init.body,init.signal);\n  abortIfNeeded(init.signal);\n  const filename=url.searchParams.get('name')||(typeof init.body?.name==='string'&&init.body.name)||'attachment.bin';\n  url.searchParams.set('filename',filename);\n  url.searchParams.set('size',String(body.size));\n  const options={...init,headers,body,credentials:init.credentials??'same-origin',mode:'same-origin',redirect:'error',cache:'no-store'};\n  delete options.duplex;\n  // Resolve fetch at call time so the separate r15 idle-session guard remains\n  // in control. Do not capture a native fetch that would bypass that guard.\n  return window.fetch(url,options);\n}};\n})();", 'session_script': "/* r47: own authenticated Host recovery, independent of translated UI text. */\n(function installCloudRecovery(target) {\n  'use strict';\n  if (target.__MEGMEET_CREATE_CLOUD_RECOVERY__) return;\n  target.__MEGMEET_CREATE_CLOUD_RECOVERY__ = function createCloudRecovery(options) {\n    const now = options.now || Date.now;\n    const later = options.setTimeout || target.setTimeout.bind(target);\n    const cancel = options.clearTimeout || target.clearTimeout.bind(target);\n    const key = 'megmeet.cloud.recovery.r47';\n    const windowMs = 300000, listeners = new Set();\n    let state = Object.freeze({status:'ready', busy:false}), disposed = false, paused = false;\n    let pending = null, hooks = null, unsubscribe = null;\n    let connectionTimer = null, retryTimer = null, refreshTimer = null, presenceTimer = null;\n    let presencePending = false, generation = 0, busyCheckedAt = 0;\n    let budget = {started:now(), attempts:0, refreshes:0}, durable = false;\n    try {\n      const saved = JSON.parse(options.storage?.getItem(key) || 'null');\n      if (saved && Number.isFinite(saved.started) && Number.isInteger(saved.attempts)\n          && Number.isInteger(saved.refreshes) && saved.attempts >= 0 && saved.refreshes >= 0\n          && now() >= saved.started && now()-saved.started < windowMs) budget = saved;\n    } catch {}\n    function publish(value) {\n      state = Object.freeze({...state,...value});\n      for (const listener of listeners) { try { listener(state); } catch {} }\n    }\n    function storeBudget() {\n      durable = false;\n      try { const value=JSON.stringify(budget); options.storage?.setItem(key,value); durable=options.storage?.getItem(key)===value; } catch {}\n    }\n    function resetOldBudget() {\n      if (now() < budget.started || now()-budget.started >= windowMs) budget={started:now(),attempts:0,refreshes:0};\n    }\n    function terminal() { return ['expired','blocked','signing_out'].includes(state.status); }\n    function clearTimers() {\n      for (const timer of [connectionTimer,retryTimer,refreshTimer,presenceTimer]) if(timer!==null)cancel(timer);\n      connectionTimer=retryTimer=refreshTimer=presenceTimer=null;\n    }\n    function auth(status) {\n      if (![401,403].includes(status) || disposed) return false;\n      generation++; clearTimers();\n      publish({status:status===401?'expired':'blocked',busy:false});\n      options.onAuth?.(status);\n      return true;\n    }\n    function active() {return !disposed&&!paused&&!terminal();}\n    async function request(path, body, keepalive=false) {\n      const controller = new AbortController();\n      let timeout;\n      const expired=new Promise((resolve,reject)=>{timeout=later(()=>{controller.abort();reject(Error('CONTROL_TIMEOUT'));},15000);});\n      try {return await Promise.race([expired,(async()=>{\n        const response=await options.request(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body),credentials:'same-origin',cache:'no-store',signal:controller.signal,...(keepalive?{keepalive:true}:{})});\n        // Keep the timeout active through body parsing; headers alone are not completion.\n        const value=response.ok&&response.status!==204?await response.json():null;\n        return {status:response.status,ok:response.ok,value};\n      })()]);}\n      finally {cancel(timeout);}\n    }\n    async function presence(present=true) {\n      if (disposed||terminal()||(present&&(paused||presencePending))) return;\n      if(present)presencePending=true;\n      const current=generation;\n      try {\n        const response=await request(options.presenceURL,{client_id:options.clientId,present},!present);\n        if (disposed||paused||!present||current!==generation) return;\n        if(auth(response.status))return;\n        if(response.status===409)void recover('host_missing');\n        else if(response.ok&&typeof response.value?.busy==='boolean'){busyCheckedAt=now();publish({busy:response.value.busy});}\n      } catch {} finally {if(present)presencePending=false;}\n    }\n    function schedulePresence() {\n      if(!active())return;\n      if(presenceTimer!==null)cancel(presenceTimer);\n      presenceTimer=later(()=>{presenceTimer=null;void presence();schedulePresence();},30000);\n    }\n    function nativeState() {\n      if(!active()||!hooks)return;\n      const value=hooks.getState();\n      if(value==='connected') {\n        if(connectionTimer!==null)cancel(connectionTimer);connectionTimer=null;\n        if(refreshTimer!==null)cancel(refreshTimer);refreshTimer=null;\n        if(retryTimer!==null)cancel(retryTimer);retryTimer=null;\n        if(!pending)publish({status:'ready'});\n      } else {\n        if(connectionTimer===null&&refreshTimer===null&&!pending&&state.status!=='recovery_failed'&&state.status!=='refresh_waiting')\n          connectionTimer=later(()=>{connectionTimer=null;if(active()&&hooks?.getState()!=='connected')void recover('native_disconnected');},8000);\n      }\n    }\n    function maybeRefresh() {\n      refreshTimer=null;\n      if(!active()||hooks?.getState()==='connected')return;\n      resetOldBudget();\n      // Unknown draft/upload/job state means keep the existing page intact.\n      let safe=false;try{safe=hooks?.canRefresh()===true;}catch{}\n      if(!safe||state.busy||!busyCheckedAt||now()-busyCheckedAt>45000||budget.refreshes>=1) {\n        publish({status:'refresh_waiting'});return;\n      }\n      budget.refreshes++;storeBudget();\n      if(!durable){publish({status:'refresh_waiting'});return;}\n      options.refresh();\n    }\n    async function recover(reason='manual') {\n      if(!active()||options.online?.()===false)return false;\n      if(pending)return pending;\n      resetOldBudget();\n      if(budget.attempts>=3){publish({status:'recovery_failed'});return false;}\n      if(connectionTimer!==null)cancel(connectionTimer);connectionTimer=null;\n      budget.attempts++;storeBudget();\n      const current=++generation;\n      publish({status:'recovering'});\n      pending=(async()=>{\n        const until=now()+120000;\n        try {\n          while(active()&&generation===current&&now()<until) {\n            const response=await request(options.openURL,{});\n            if(!active()||generation!==current)return false;\n            if(auth(response.status))return false;\n            if(response.status===202) {\n              const value=response.value;\n              if(!['starting','queued'].includes(value?.status))throw Error('INVALID_PENDING');\n              await new Promise(resolve=>later(resolve,value.status==='starting'?1000:5000));continue;\n            }\n            if(!response.ok)throw Error('OPEN_FAILED');\n            // Never replay the failed business request. Only replace transport.\n            hooks?.reconnect();\n            publish({status:hooks?.getState()==='connected'?'ready':'recovering'});\n            void presence();\n            if(refreshTimer!==null)cancel(refreshTimer);\n            refreshTimer=later(maybeRefresh,30000);\n            return true;\n          }\n          throw Error('OPEN_TIMEOUT');\n        } catch {\n          if(active()&&generation===current) {\n            publish({status:budget.attempts>=3?'recovery_failed':'recovering'});\n            if(budget.attempts<3)retryTimer=later(()=>{retryTimer=null;void recover('retry');},5000);\n          }\n          return false;\n        } finally {pending=null;}\n      })();\n      return pending;\n    }\n    function attachNative(value) {\n      unsubscribe?.();hooks=value;unsubscribe=hooks.subscribe(nativeState);nativeState();\n      if(state.status==='recovering')hooks.reconnect();\n      return()=>{if(hooks!==value)return;unsubscribe?.();unsubscribe=null;hooks=null;};\n    }\n    function start(){if(disposed)return;paused=false;void presence();schedulePresence();nativeState();}\n    function pause(){if(disposed||paused)return;void presence(false);paused=true;generation++;clearTimers();}\n    const api=Object.freeze({\n      getSnapshot:()=>state,\n      subscribe:fn=>{listeners.add(fn);return()=>listeners.delete(fn);},\n      recover,attachNative,auth,start,pause,\n      busy:value=>{if(typeof value==='boolean'){busyCheckedAt=now();publish({busy:value});}},\n      hasNative:()=>!!hooks,\n      dispose(){pause();disposed=true;unsubscribe?.();listeners.clear();},\n    });\n    return api;\n  };\n})(globalThis);\n\n(function installWebSession(){\n  'use strict';\n  const original=window.fetch.bind(window),listeners=new Set();\n  const activityURL='/v1/personal-cloud/web/activity';\n  let mounted=false,activityPending=false,lastActivity=0,pollPending=false,pollTimer=null,requestsPending=0;\n  let snapshot=Object.freeze({status:'ready',busy:false}),panel=null;\n  const watchedDocuments=new Map(),watchedFrames=new Map();\n  const events=['pointerdown','keydown','input','wheel','touchstart'];\n  let tabStorage;try{tabStorage=sessionStorage;}catch{}\n  const recovery=globalThis.__MEGMEET_CREATE_CLOUD_RECOVERY__({\n    request:original,openURL:'/v1/personal-cloud/open',presenceURL:'/v1/personal-cloud/presence',\n    clientId:crypto.randomUUID(),storage:tabStorage,online:()=>navigator.onLine!==false,\n    refresh:()=>location.reload(),\n  });\n  globalThis.__MEGMEET_CLOUD_RECOVERY__=recovery;\n  function publish(value){snapshot=Object.freeze({...snapshot,...value});for(const fn of listeners){try{fn(snapshot);}catch{}}renderStatus();}\n  recovery.subscribe(publish);\n  function pathOf(input){try{const url=new URL(typeof input==='string'?input:input?.url||String(input),location.href);return url.origin===location.origin?url.pathname:'';}catch{return '';}}\n  function nativePath(path){return ['/api/','/plugins/','/assets/','/ext/','/__megmeet/','/v1/personal-cloud/'].some(prefix=>path.startsWith(prefix));}\n  function terminal(){return ['expired','blocked','signing_out'].includes(snapshot.status);}\n  function renderStatus(){\n    if(!mounted)return;\n    const messages={\n      recovering:'正在恢复连接，当前输入会保留…',\n      recovery_failed:'暂时未能恢复连接。当前输入已保留，请稍后重新连接。',\n      refresh_waiting:'连接仍未恢复。请先处理当前草稿、附件或任务，再刷新页面。',\n      expired:'登录已失效。请先保存当前输入，再重新登录。',\n      blocked:'当前账号暂时无法使用麦米，请联系管理员确认授权。',\n    };\n    const message=messages[snapshot.status];\n    if(!message){panel?.remove();panel=null;return;}\n    if(!panel){\n      panel=document.createElement('section');panel.id='megmeet-connection-status';panel.setAttribute('role','status');\n      panel.style.cssText='position:fixed;right:18px;bottom:18px;max-width:440px;z-index:2147483646;padding:12px 16px;border:1px solid #cad9cd;border-radius:12px;background:#f9faf6;color:#254337;font:14px/1.6 system-ui;box-shadow:0 4px 20px #173a5018';\n      document.body.append(panel);\n    }\n    panel.replaceChildren();const text=document.createElement('span');text.textContent=message;panel.append(text);\n    if(snapshot.status==='expired'){\n      const button=document.createElement('a');button.textContent='重新登录';button.href='/v1/iam/login?return_to=%2Fmaimi%2Fweb%2F';button.style.marginLeft='12px';panel.append(button);\n    }else if(['recovery_failed','refresh_waiting'].includes(snapshot.status)){\n      const button=document.createElement('button');button.textContent='重新连接';button.style.marginLeft='12px';button.onclick=()=>void recovery.recover('manual');panel.append(button);\n    }\n  }\n  globalThis.__MEGMEET_WEB_SESSION__=Object.freeze({\n    getSnapshot:()=>snapshot,subscribe:fn=>{listeners.add(fn);return()=>listeners.delete(fn);},\n    resume:()=>{if(terminal())renderStatus();else void recovery.recover('manual');},\n    safeToRefresh:()=>!terminal()&&requestsPending===0,\n    logout:async()=>{\n      if(terminal())return;const previous=snapshot;recovery.pause();publish({status:'signing_out'});\n      try{const response=await original('/v1/iam/logout',{method:'POST',credentials:'same-origin'});if(!response.ok)throw Error('LOGOUT_FAILED');location.replace('/maimi/');}\n      catch(error){publish(previous);recovery.start();throw error;}\n    },\n  });\n  async function statusResponse(response){\n    if(recovery.auth(response.status))return;\n    if(response.status===409){void recovery.recover('host_missing');return;}\n    if(!response.ok||terminal())return;\n    const value=await response.json();\n    if(value.status==='released')void recovery.recover('host_missing');\n    if(value.status==='ready')recovery.busy(value.busy);\n  }\n  async function markActivity(){\n    if(terminal()||activityPending||Date.now()-lastActivity<15000)return;\n    lastActivity=Date.now();activityPending=true;\n    try{await statusResponse(await original(activityURL,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}',credentials:'same-origin',cache:'no-store'}));}catch{}finally{activityPending=false;}\n  }\n  const userActivity=event=>{if(event.isTrusted===true)void markActivity();};\n  function watchDocument(doc){\n    if(!doc||watchedDocuments.has(doc))return;\n    for(const event of events)doc.addEventListener(event,userActivity,{capture:true,passive:true});\n    function scan(){for(const frame of doc.querySelectorAll?.('iframe')||[]){if(watchedFrames.has(frame))continue;const loaded=()=>{try{watchDocument(frame.contentDocument);}catch{}};watchedFrames.set(frame,loaded);frame.addEventListener('load',loaded);loaded();}}\n    const observer=typeof MutationObserver==='function'?new MutationObserver(scan):null;\n    watchedDocuments.set(doc,()=>{observer?.disconnect();for(const event of events)doc.removeEventListener(event,userActivity,true);});\n    if(doc.documentElement)observer?.observe(doc.documentElement,{childList:true,subtree:true});scan();\n  }\n  async function checkStatus(){\n    if(terminal()||pollPending)return;pollPending=true;\n    try{await statusResponse(await original(activityURL,{credentials:'same-origin',cache:'no-store'}));}catch{}finally{pollPending=false;}\n  }\n  window.fetch=async(...args)=>{\n    const path=pathOf(args[0]),native=nativePath(path);\n    if(native&&terminal())return new Response(JSON.stringify({detail:snapshot.status==='blocked'?'account_unavailable':'authentication_required'}),{status:snapshot.status==='blocked'?403:401,headers:{'Content-Type':'application/json'}});\n    if(native)requestsPending++;\n    try{\n      const response=await original(...args);\n      // A project-specific 403 is not proof that the employee account is disabled.\n      if(native&&response.status===401)recovery.auth(response.status);\n      if(native&&response.status===409){try{if((await response.clone().json())?.detail==='personal_cloud_open_required')void recovery.recover('host_missing');}catch{}}\n      return response;\n    }finally{if(native)requestsPending--;}\n  };\n  function mount(){if(mounted)return;mounted=true;watchDocument(document);recovery.start();renderStatus();pollTimer=setInterval(checkStatus,30000);}\n  window.addEventListener('pagehide',()=>{recovery.pause();if(pollTimer!==null)clearInterval(pollTimer);pollTimer=null;});\n  window.addEventListener('pageshow',()=>{if(mounted&&!terminal()){recovery.start();if(pollTimer===null)pollTimer=setInterval(checkStatus,30000);}});\n  window.addEventListener('online',()=>{if(!terminal())void recovery.recover('online');});\n  document.readyState==='loading'?document.addEventListener('DOMContentLoaded',mount,{once:true}):mount();\n})();\n", 'image_script': "(()=>{\n'use strict';\nif(globalThis.__MEGMEET_IMAGE_UPLOAD_INSTALLED__)return;\nglobalThis.__MEGMEET_IMAGE_UPLOAD_INSTALLED__=true;\n// Installed after session.js: this is the existing r15 idle/auth guard.\nconst guardedFetch=window.fetch.bind(window),imagePath='/v1/personal-cloud/web/image';\nconst imageLimit=8*1024*1024,totalLimit=16*1024*1024,promptLimit=32*1024*1024;\nconst responseLimit=Math.ceil(imageLimit/3)*4+16384;\nconst mediaTypes=new Set(['image/png','image/jpeg','image/webp','image/gif']);\nfunction aborted(signal){if(signal?.aborted)throw signal.reason??new DOMException('The operation was aborted.','AbortError');}\nclass ImageUploadProblem extends Error{}\nfunction problem(message){return new ImageUploadProblem(message);}\nfunction decode(data){\n  if(typeof data!=='string'||data.length===0||data.length>Math.ceil(imageLimit/3)*4||data.length%4!==0||!/^[A-Za-z0-9+/]*={0,2}$/.test(data))throw problem('图片内容无效或超过8 MiB，请重新选择图片。');\n  let text;try{text=atob(data);}catch{throw problem('图片内容无效，请重新选择图片。');}\n  if(text.length>imageLimit||btoa(text)!==data)throw problem('图片内容无效或超过8 MiB，请重新选择图片。');\n  const bytes=new Uint8Array(text.length);for(let i=0;i<text.length;i++)bytes[i]=text.charCodeAt(i);\n  return bytes;\n}\nfunction mediaOf(bytes){\n  const at=(offset,values)=>values.every((value,index)=>bytes[offset+index]===value);\n  if(at(0,[137,80,78,71,13,10,26,10]))return 'image/png';\n  if(at(0,[255,216,255]))return 'image/jpeg';\n  if(at(0,[71,73,70,56])&&(bytes[4]===55||bytes[4]===57)&&bytes[5]===97)return 'image/gif';\n  if(bytes.length>=12&&at(0,[82,73,70,70])&&at(8,[87,69,66,80]))return 'image/webp';\n  return '';\n}\nasync function boundedJson(response,signal){\n  const reader=response.body?.getReader();if(!reader)throw problem('图片处理服务返回异常，请稍后重试。');\n  const chunks=[];let bytes=0,done=false;\n  try{while(true){aborted(signal);const item=await reader.read();aborted(signal);if(item.done){done=true;break;}bytes+=item.value.byteLength;if(bytes>responseLimit)throw problem('图片处理服务返回的内容过大。');chunks.push(item.value);}}\n  finally{if(!done){try{await reader.cancel();}catch{}}try{reader.releaseLock();}catch{}}\n  try{return JSON.parse(await new Blob(chunks).text());}catch{throw problem('图片处理服务返回异常，请稍后重试。');}\n}\nfunction serviceError(status,detail){\n  if(status===401)return '登录已失效，请重新登录后发送图片。';\n  if(detail==='personal_cloud_open_required')return '云端工作区已释放，请重新进入后发送图片。';\n  const messages={personal_cloud_image_invalid:'无法识别图片，请重新选择完整图片。',personal_cloud_image_type_unsupported:'请使用PNG、JPEG、GIF或WebP图片。',personal_cloud_image_too_large:'图片超过8 MiB，请缩小后重新上传。',personal_cloud_image_still_encrypted:'图片仍是加密内容，安全网关尚未完成解密，请联系管理员。',personal_cloud_image_busy:'图片处理繁忙，请稍后重试。'};\n  return messages[detail]??'图片上传处理失败，请稍后重试。';\n}\nfunction errorResponse(envelope,error){\n  return new Response(JSON.stringify({type:'server-response',rpcId:envelope.rpcId,result:{ok:false,error:{code:'session/image-upload-failed',message:error.message,details:{reason:'IMAGE_GATEWAY_UPLOAD_FAILED'}}}}),{status:200,headers:{'Content-Type':'application/json','Cache-Control':'no-store'}});\n}\nwindow.fetch=async(input,init)=>{\n  const options=init??{};let url;\n  try{url=new URL(typeof input?.url==='string'?input.url:input,location.href);}catch{return guardedFetch(input,init);}\n  const endpoint=url.pathname==='/api/session/prompt'?'session/prompt':url.pathname==='/api/subagents/prompt'?'subagents/prompt':'';\n  if(!endpoint||url.origin!==location.origin||(options.method??'GET').toUpperCase()!=='POST'||typeof options.body!=='string'||new Headers(options.headers).get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/json')return guardedFetch(input,init);\n  let envelope;try{envelope=JSON.parse(options.body);}catch{return guardedFetch(input,init);}\n  const content=envelope?.payload?.args?.request?.content;\n  if(envelope?.type!=='client-request'||typeof envelope.rpcId!=='string'||envelope.method!==endpoint||!Array.isArray(content)||!content.some(part=>part?.type==='image'))return guardedFetch(input,init);\n  try{\n    aborted(options.signal);\n    if(url.protocol!=='https:'||(url.port!==''&&url.port!=='443')||url.username||url.password||url.hash)throw problem('图片上传必须通过本站HTTPS 443入口。');\n    if(options.body.length>promptLimit||new Blob([options.body]).size>promptLimit)throw problem('本次消息内容过大，请减少图片后重试。');\n    const images=content.filter(part=>part?.type==='image');if(images.length>8)throw problem('一次最多发送8张图片，请分批发送。');\n    let originalTotal=0,plainTotal=0;const replacements=new Map();\n    // Validate every source before sending the first image. Ciphertext headers\n    // are deliberately allowed here: only the gateway response must be an image.\n    const sources=images.map(part=>{\n      if(!mediaTypes.has(part.mediaType)||typeof part.data!=='string')throw problem('图片内容无效，请重新选择图片。');\n      const bytes=decode(part.data);originalTotal+=bytes.byteLength;\n      if(originalTotal>totalLimit)throw problem('本次图片总大小超过16 MiB，请分批发送。');\n      if(part.name!==undefined&&(typeof part.name!=='string'||part.name.length>255))throw problem('图片文件名无效，请重新选择图片。');\n      const name=part.name||'image.'+({'image/png':'png','image/jpeg':'jpg','image/gif':'gif','image/webp':'webp'}[part.mediaType]);\n      return {part,bytes,name};\n    });\n    for(const source of sources){\n      aborted(options.signal);\n      const target=new URL(imagePath,location.origin);target.searchParams.set('filename',source.name);target.searchParams.set('size',String(source.bytes.byteLength));\n      // Re-enter the current chain for a non-prompt path; never bypass the\n      // r15 guard or use a saved native fetch for image preprocessing.\n      const response=await window.fetch(target,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:new Blob([source.bytes],{type:'application/octet-stream'}),signal:options.signal,credentials:'same-origin',mode:'same-origin',redirect:'error',cache:'no-store'});\n      const value=await boundedJson(response,options.signal);if(!response.ok)throw problem(serviceError(response.status,value?.detail));\n      const bytes=decode(value?.data);\n      if(!mediaTypes.has(value?.mediaType)||mediaOf(bytes)!==value.mediaType||typeof value?.name!=='string'||value.name.length>255)throw problem('图片处理服务未返回有效图片，请重新上传。');\n      plainTotal+=bytes.byteLength;if(plainTotal>totalLimit)throw problem('解密后的图片总大小超过16 MiB，请分批发送。');\n      replacements.set(source.part,{...source.part,mediaType:value.mediaType,data:value.data,name:value.name});\n    }\n    envelope.payload.args.request.content=content.map(part=>replacements.get(part)??part);\n    const body=JSON.stringify(envelope);if(new Blob([body]).size>promptLimit)throw problem('本次消息内容过大，请减少图片后重试。');\n    aborted(options.signal);\n    return guardedFetch(input,{...options,body});\n  }catch(error){\n    aborted(options.signal);\n    // A fixed message prevents arbitrary transport/server text from exposing\n    // credentials or file contents; our own messages contain no user data.\n    const known=error instanceof ImageUploadProblem;\n    return errorResponse(envelope,known?error:problem('图片上传处理失败，请稍后重试。'));\n  }\n};\n})();"}


from .personal_cloud_queue import ENTRY_SCRIPT, with_queue_recovery
from pathlib import Path
# Omit the composer from the admission path and vice versa. Keep the shared
# handoff implementation inside its closure, with no additional script fetch.
_draft_source = Path(__file__).with_name('browser_draft.js').read_text(encoding='utf8')
_draft_common, _draft_pages = _draft_source.split('  // --- admission only ---\n')
_draft_start, _draft_finish = _draft_pages.split('  // --- workspace only ---\n')
_WAITING_DRAFT = _draft_common + _draft_start + '})();\n'
_WORKSPACE_DRAFT = _draft_common + _draft_finish
WEB_SCRIPTS['entry_script'] = '\n;\n'.join((
    Path(__file__).with_name('browser_entry_timing.js').read_text(encoding='utf8'), _WAITING_DRAFT, ENTRY_SCRIPT))
WEB_SCRIPTS['session_script'] = with_queue_recovery(WEB_SCRIPTS['session_script'])

# These programs contain no server-rendered identity or business data. The
# content address changes whenever a reviewed bridge changes, including files.
LOAD_TIMING_SCRIPT = "/* R54: bounded local timings only; no account, request body, URL or token. */\n(function installEntryTiming(target) {\n  'use strict';\n  if (target.__MEGMEET_ENTRY_TIMING__) return;\n  const phases = new Set(['entry_start','workspace_request','workspace_ready',\n    'bridge_ready','dom_ready','page_loaded','transport_ready']);\n  const now = () => Number.isFinite(target.performance?.now?.()) ? target.performance.now() : Date.now();\n  const started = now(), values = Object.create(null), handoffKey = 'megmeet.entry.timings.r54';\n  let previousOpenMs = null;\n  try {\n    const stored = target.sessionStorage?.getItem(handoffKey);\n    target.sessionStorage?.removeItem(handoffKey);\n    const raw = JSON.parse(stored || 'null');\n    if (raw && Object.keys(raw).length === 2 && raw.version === 1 &&\n        Number.isInteger(raw.workspace_ms) && raw.workspace_ms >= 0 && raw.workspace_ms <= 600000)\n      previousOpenMs = raw.workspace_ms;\n  } catch {}\n  function mark(phase) {\n    if (!phases.has(phase) || Object.hasOwn(values, phase)) return;\n    values[phase] = Math.max(0, Math.min(600000, Math.round(now() - started)));\n    try { target.performance?.mark?.('megmeet.entry.' + phase); } catch {}\n  }\n  target.__MEGMEET_ENTRY_TIMING__ = Object.freeze({\n    mark,\n    getSnapshot: () => Object.freeze({version:1, previous_workspace_ms:previousOpenMs, phases:Object.freeze({...values})}),\n    handoff() {\n      if (!Object.hasOwn(values,'workspace_ready')) return;\n      try { target.sessionStorage?.setItem(handoffKey, JSON.stringify({version:1,workspace_ms:values.workspace_ready})); } catch {}\n    },\n  });\n  target.document?.addEventListener?.('DOMContentLoaded', () => mark('dom_ready'), {once:true});\n  target.addEventListener?.('load', () => mark('page_loaded'), {once:true});\n})(globalThis);\n"
_JOURNEY = Path(__file__).with_name('browser_journey.js').read_text(encoding='utf8') + '\n;\n'
WEB_SCRIPTS['entry_script'] = LOAD_TIMING_SCRIPT + _JOURNEY + WEB_SCRIPTS['entry_script']
WEB_SCRIPTS['entry_script'] = WEB_SCRIPTS['entry_script'].replace(
    'async function enter() {', "async function enter() {\n  globalThis.__MEGMEET_ENTRY_TIMING__?.mark('entry_start');")
WEB_SCRIPTS['entry_script'] = WEB_SCRIPTS['entry_script'].replace(
    "globalThis.__MEGMEET_ENTRY_TIMING__?.mark('workspace_ready');",
    "globalThis.__MEGMEET_ENTRY_TIMING__?.mark('workspace_ready');\n      globalThis.__MEGMEET_ENTRY_TIMING__?.handoff();", 1)
# The native connection hook already owns readiness. Do not infer readiness
# from translated UI text or replay a failed business request.
WEB_SCRIPTS['session_script'] = WEB_SCRIPTS['session_script'].replace(
    "      if(value==='connected') {",
    "      if(value==='connected') {\n        target.__MEGMEET_ENTRY_TIMING__?.mark('transport_ready');")
from .workspace_session_bridge import adapt_session_script
WEB_SCRIPTS['session_script'] = adapt_session_script(WEB_SCRIPTS['session_script'])
from .workspace_contention import adapt_contention_session, credential_manifest
WEB_SCRIPTS['session_script'] = adapt_contention_session(WEB_SCRIPTS['session_script'])

WEB_BRIDGE_BODY = ('(function(){\n' +
    'if(globalThis.__MEGMEET_WEB_BRIDGE_R54_INSTALLED__)return;\n' +
    'globalThis.__MEGMEET_WEB_BRIDGE_R54_INSTALLED__=true;\n' +
    LOAD_TIMING_SCRIPT + '\n;\n' + '\n;\n'.join(WEB_SCRIPTS[name] for name in
      ('upload_script','session_script','image_script')) + '\n;\n' + PREVIOUS_FILES_SCRIPT +
    "\nglobalThis.__MEGMEET_ENTRY_TIMING__?.mark('bridge_ready');\n})();\n")
WEB_BRIDGE_DIGEST = hashlib.sha256(WEB_BRIDGE_BODY.encode('utf-8')).hexdigest()
WEB_BRIDGE_PATH = '/maimi/web/bridge-' + WEB_BRIDGE_DIGEST + '.js'

# Older draft/queue submissions can carry inline image data even when regular
# composer uploads use native receipts. Send that source through the same named
# browser multipart protocol as file uploads; leave the frozen bundle above intact.
PREVIOUS_IMAGE_SCRIPT = WEB_SCRIPTS['image_script']
_image_raw_request = """const response=await window.fetch(target,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:new Blob([source.bytes],{type:'application/octet-stream'}),signal:options.signal"""
_image_form_request = """const form=new FormData();
      form.append('file',new Blob([source.bytes],{type:source.part.mediaType}),source.name);
      const response=await window.fetch(target,{method:'POST',body:form,signal:options.signal"""
if PREVIOUS_IMAGE_SCRIPT.count(_image_raw_request) != 1:
    raise ValueError('Inline image transport changed; verify its upload protocol.')
WEB_SCRIPTS['image_script'] = PREVIOUS_IMAGE_SCRIPT.replace(_image_raw_request, _image_form_request)

# R56 standard file upload; legacy r54 bundle bytes stay available unchanged.
R56_UPLOAD_SCRIPT = "(()=>{\n'use strict';\nconst uploadPath='/api/session/uploadFileBinary',maximumBytes=32*1024*1024-64*1024;\nconst tooLarge='文件过大，请将单个文件控制在31.9 MiB以内。';\nconst encryptedMessage='文件上传后仍处于公司加密状态，尚未通过安全网关解密。请联系管理员检查上传策略。';\nfunction showEncryptedUploadError(){\n  if(!document.body)return;\n  let panel=document.querySelector('[data-megmeet-upload-encrypted-error]');\n  if(panel)return;\n  panel=document.createElement('div');panel.setAttribute('data-megmeet-upload-encrypted-error','');panel.setAttribute('role','alert');\n  panel.style.cssText='position:fixed;top:20px;left:50%;transform:translateX(-50%);z-index:1000;width:min(560px,calc(100vw - 40px));box-sizing:border-box;padding:14px 44px 14px 16px;border:1px solid #d8aaa1;border-radius:12px;background:#fff8f5;color:#6d3025;box-shadow:0 4px 20px #0002;font-size:14px;line-height:1.6;';\n  const text=document.createElement('span');text.textContent=encryptedMessage;panel.append(text);\n  const close=document.createElement('button');close.type='button';close.textContent='×';close.setAttribute('aria-label','关闭上传提示');\n  close.style.cssText='position:absolute;right:10px;top:8px;border:0;background:transparent;color:inherit;font-size:24px;cursor:pointer;';\n  close.addEventListener('click',()=>panel.remove());panel.append(close);document.body.append(panel);\n}\nfunction abortIfNeeded(signal){if(signal?.aborted)throw signal.reason??new DOMException('The operation was aborted.','AbortError');}\nfunction cancelReader(reader,reason){try{void reader.cancel(reason).catch(()=>{});}catch{}}\nasync function collectBody(body,signal){\n  abortIfNeeded(signal);\n  // Keep the original browser File/Blob, allowing the corporate upload\n  // inspection layer to see a normal named FormData file part.\n  if(body instanceof Blob){\n    if(body.size>maximumBytes)throw new Error(tooLarge);\n    return body;\n  }\n  if(!(body instanceof ReadableStream))throw new TypeError('不支持的上传文件类型。');\n  const reader=body.getReader(),parts=[];let size=0,completed=false;\n  const onAbort=()=>cancelReader(reader,signal?.reason);\n  signal?.addEventListener('abort',onAbort,{once:true});\n  try{\n    while(true){\n      abortIfNeeded(signal);\n      const item=await reader.read();\n      abortIfNeeded(signal);\n      if(item.done){completed=true;break;}\n      if(!(item.value instanceof Uint8Array))throw new TypeError('上传文件流包含无效数据。');\n      size+=item.value.byteLength;\n      if(size>maximumBytes)throw new Error(tooLarge);\n      parts.push(item.value.slice());\n    }\n    return new Blob(parts,{type:'application/octet-stream'});\n  }finally{\n    signal?.removeEventListener('abort',onAbort);\n    if(!completed)cancelReader(reader);\n    try{reader.releaseLock();}catch{}\n  }\n}\nglobalThis.__DSH_FILE_UPLOAD__={fetch:async(input,init={})=>{\n  const url=new URL(input,document.baseURI);\n  if(url.origin!==location.origin||url.protocol!=='https:'||(url.port!==''&&url.port!=='443')||url.username||url.password||url.pathname!==uploadPath||url.hash||(init.method??'GET').toUpperCase()!=='POST')throw new Error('文件上传必须通过本站HTTPS 443入口。');\n  const headers=new Headers(init.headers);\n  if(headers.get('content-type')?.split(';',1)[0].trim().toLowerCase()!=='application/octet-stream')throw new TypeError('文件上传格式无效。');\n  const body=await collectBody(init.body,init.signal);\n  abortIfNeeded(init.signal);\n  const filename=url.searchParams.get('name')||(typeof init.body?.name==='string'&&init.body.name)||'attachment.bin';\n  url.searchParams.set('filename',filename);\n  url.searchParams.set('size',String(body.size));\n  const form=new FormData();\n  form.append('file',body,filename);\n  // Boundary and content length belong to the browser. Existing URL filename\n  // and original size remain available to the corporate gateway as before.\n  headers.delete('content-type');headers.delete('content-length');\n  const options={...init,headers,body:form,credentials:init.credentials??'same-origin',mode:'same-origin',redirect:'error',cache:'no-store'};\n  delete options.duplex;\n  const response=await window.fetch(url,options);\n  if(response.status===422){\n    let value;try{value=await response.clone().json();}catch{}\n    if(value?.detail==='personal_cloud_upload_still_encrypted'){showEncryptedUploadError();throw new Error(encryptedMessage);}\n  }\n  // A rejected encrypted upload is never retried as raw bytes or base64.\n  return response;\n}};\n})();\n"

UPLOAD_SCRIPT = r"""(() => {
  'use strict';
  const maxFileBytes = 32 * 1024 * 1024 - 64 * 1024;
  const tooLarge = '文件过大，请将单个文件控制在 31.9 MiB 以内。';
  const encrypted = '公司安全网关尚未放行可读内容，请联系管理员检查此文件的上传策略。';

  function showFailure(filename, message) {
    if (!document.body) return;
    let panel = document.querySelector('[data-maimi-upload-alert]');
    if (!panel) {
      panel = document.createElement('div');
      panel.setAttribute('role', 'alert');
      panel.setAttribute('data-maimi-upload-alert', '');
      panel.style.cssText = 'position:fixed;top:16px;left:50%;transform:translateX(-50%);z-index:1000;max-height:40vh;overflow:auto;width:min(540px,90vw);padding:12px 42px 12px 16px;border:1px solid #dbc3b3;border-radius:12px;background:#fffaf5;color:#592f22;box-shadow:0 4px 20px #0002;line-height:1.6;overflow-wrap:anywhere';
      const close = document.createElement('button');
      close.type = 'button';
      close.textContent = '×';
      close.setAttribute('aria-label', '关闭上传提示');
      close.style.cssText = 'position:absolute;right:8px;top:5px;border:0;background:transparent;color:inherit;font-size:22px;cursor:pointer';
      close.addEventListener('click', () => panel.remove());
      panel.append(close);
      document.body.append(panel);
    }
    const items = Array.from(panel.querySelectorAll('[data-upload-name]'));
    let row = items.find(item => item.dataset.uploadName === filename);
    if (!row) {
      if (items.length >= 8) items[0].remove();
      row = document.createElement('div');
      row.dataset.uploadName = filename;
      panel.append(row);
    }
    row.textContent = filename + '：' + message;
  }

  function clearFailure(filename) {
    const panel = document.querySelector('[data-maimi-upload-alert]');
    if (!panel) return;
    for (const row of panel.querySelectorAll('[data-upload-name]')) {
      if (row.dataset.uploadName === filename) row.remove();
    }
    if (!panel.querySelector('[data-upload-name]')) panel.remove();
  }

  function errorMessage(status, payload) {
    const codes = [payload?.detail, payload?.error?.code, payload?.error?.details?.reason];
    if (codes.includes('personal_cloud_upload_still_encrypted')) return encrypted;
    if (codes.some(code => ['storage_quota_exceeded','storage_global_quota_exceeded','storage_backend_capacity_low','workspace_storage_quota_exceeded'].includes(code))) return '文件存储空间不足，请清理过期文件或联系管理员。';
    if (status === 413 || codes.includes('storage_upload_too_large')) return tooLarge;
    if (status === 401) return '登录已过期，请重新登录后重试上传。';
    if (status === 403) return '当前账号没有此次上传权限。';
    if (codes.some(code => ['personal_cloud_open_required','personal_cloud_lease_expired','personal_cloud_lease_invalid'].includes(code))) return '工作区连接已失效，请重新进入工作区后重试上传。';
    if (codes.some(code => ['personal_cloud_capacity_busy','personal_cloud_owner_busy'].includes(code)) || status === 429) return '工作区正忙，请稍后点击文件卡重试。';
    if ([502,503,504].includes(status)) return '上传服务暂时不可用，请稍后点击文件卡重试。';
    return '未取得文件接收回执，请点击文件卡重试。';
  }

  function validReceipt(value, expectsImage) {
    if (typeof value?.receiptId !== 'string' || !value.receiptId) return false;
    const ref = expectsImage ? value.image : value.file;
    const count = number => Number.isSafeInteger(number) && number >= 0;
    if (typeof ref?.attachmentId !== 'string' || !ref.attachmentId || !count(ref.bytes)) return false;
    if (!expectsImage) return typeof ref.name === 'string';
    const dimensions = size => count(size?.width) && count(size?.height);
    return ['image/png','image/jpeg','image/webp','image/gif'].includes(ref.mediaType) &&
      dimensions(ref) && (ref.name === undefined || typeof ref.name === 'string') &&
      (ref.originalDimensions === undefined || dimensions(ref.originalDimensions));
  }

  async function uploadBody(body, signal) {
    signal?.throwIfAborted();
    if (body instanceof Blob) {
      if (body.size > maxFileBytes) throw new RangeError(tooLarge);
      return body;
    }
    if (!(body instanceof ReadableStream)) throw new TypeError('文件读取失败，请重新选择文件。');
    const reader = body.getReader();
    const onAbort = () => { void reader.cancel(signal.reason).catch(() => {}); };
    signal?.addEventListener('abort', onAbort, {once:true});
    let size = 0, finished = false;
    const parts = [];
    try {
      while (true) {
        signal?.throwIfAborted();
        const item = await reader.read();
        signal?.throwIfAborted();
        if (item.done) { finished = true; break; }
        if (!(item.value instanceof Uint8Array)) throw new TypeError('文件读取失败，请重新选择文件。');
        size += item.value.byteLength;
        if (size > maxFileBytes) throw new RangeError(tooLarge);
        parts.push(item.value.slice());
      }
      return new Blob(parts, {type:'application/octet-stream'});
    } finally {
      signal?.removeEventListener('abort', onAbort);
      if (!finished) void reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }

  globalThis.__DSH_FILE_UPLOAD__ = {fetch: async (input, init = {}) => {
    const url = new URL(input, document.baseURI);
    if (url.origin !== location.origin || url.protocol !== 'https:' || (url.port && url.port !== '443') ||
        url.username || url.password || url.hash || url.pathname !== '/api/session/uploadFileBinary' ||
        (init.method ?? 'GET').toUpperCase() !== 'POST') throw new Error('文件上传必须通过本站 HTTPS 443 入口。');
    const headers = new Headers(init.headers);
    if (headers.get('content-type')?.split(';', 1)[0].trim().toLowerCase() !== 'application/octet-stream') throw new TypeError('文件上传格式无效。');
    const filename = url.searchParams.get('name') || init.body?.name || 'attachment.bin';
    let body;
    try {
      body = await uploadBody(init.body, init.signal);
    } catch (error) {
      if (!init.signal?.aborted) showFailure(filename, error instanceof RangeError ? tooLarge : '文件读取失败，请重新选择文件。');
      throw error;
    }
    init.signal?.throwIfAborted();
    url.searchParams.set('filename', filename);
    url.searchParams.set('size', String(body.size));
    const form = new FormData();
    form.append('file', body, filename);
    headers.delete('content-type');
    headers.delete('content-length');
    const options = {...init, headers, body:form, credentials:init.credentials ?? 'same-origin',
      mode:'same-origin', redirect:'error', cache:'no-store'};
    delete options.duplex;
    let response;
    try {
      response = await window.fetch(url, options);
    } catch (error) {
      if (!init.signal?.aborted) showFailure(filename, '上传连接中断，请检查网络后点击文件卡重试。');
      throw error;
    }
    let payload;
    try { payload = await response.clone().json(); } catch {}
    init.signal?.throwIfAborted();
    const invalidSuccess = payload?.ok === true && !validReceipt(payload.value, url.searchParams.has('mediaType'));
    if (response.status !== 200 || payload?.ok !== true || invalidSuccess) {
      const message = errorMessage(response.status, payload);
      showFailure(filename, message);
      if (invalidSuccess || payload?.detail === 'personal_cloud_upload_still_encrypted') throw new Error(message);
    } else {
      clearFailure(filename);
    }
    return response;
  }};
})();"""

router=APIRouter()

@router.get('/maimi/confidential',include_in_schema=False)
def previous_workspace_bookmark():
    return RedirectResponse('/maimi/web/',status_code=303,headers=HEADERS)

router.include_router(image_router)
router.include_router(file_router)
router.include_router(web_idle.router)
PUBLIC_WEB_PATHS=frozenset((WEB_BRIDGE_PATH,'/maimi/web/','/maimi/web/entry.js','/maimi/web/session.js','/maimi/web/upload.js','/maimi/web/image.js','/maimi/web/files.js'))
# Fixed public program bytes: preload independently of private worker startup.
from .cosmic_entry import ASSETS as COSMIC_ASSETS, WAITING_HTML
BRIDGE_ASSETS={}
BRIDGE_URLS={}
from pathlib import Path

_previous_session = WEB_SCRIPTS['session_script']
WEB_SCRIPTS['session_script'] = LOAD_TIMING_SCRIPT + '\n' + Path(__file__).with_name('cloud_session.js').read_text(encoding='utf8')
BRIDGE_PROGRAMS={'upload':UPLOAD_SCRIPT,'session':WEB_SCRIPTS['session_script'],
                 'image':WEB_SCRIPTS['image_script'],'files':FILES_SCRIPT}
for _name,_body in BRIDGE_PROGRAMS.items():
    _digest=hashlib.sha256(_body.encode()).hexdigest()
    _url='/maimi/web/static/'+_digest+'-'+_name+'.js'
    BRIDGE_URLS[_name]=_url
    BRIDGE_ASSETS[_url]=(_body,_digest)
# A rolling update can serve the HTML and its next request from different hosts.
# A previous page still uses the immutable URL; new pages use the stable endpoint.
_prior_files_digest = hashlib.sha256(PREVIOUS_FILES_SCRIPT.encode()).hexdigest()
_prior_image_digest = hashlib.sha256(PREVIOUS_IMAGE_SCRIPT.encode()).hexdigest()
BRIDGE_ASSETS['/maimi/web/static/' + _prior_image_digest + '-image.js'] = (PREVIOUS_IMAGE_SCRIPT, _prior_image_digest)
BRIDGE_ASSETS['/maimi/web/static/' + _prior_files_digest + '-files.js'] = (PREVIOUS_FILES_SCRIPT, _prior_files_digest)
BRIDGE_URLS['files'] = '/maimi/web/files.js'
_previous_session_digest = hashlib.sha256(_previous_session.encode()).hexdigest()
BRIDGE_ASSETS['/maimi/web/static/' + _previous_session_digest + '-session.js'] = (_previous_session, _previous_session_digest)
BRIDGE_URLS['session'] = '/maimi/web/session.js'
_prior_upload_digest = hashlib.sha256(R56_UPLOAD_SCRIPT.encode()).hexdigest()
BRIDGE_ASSETS['/maimi/web/static/' + _prior_upload_digest + '-upload.js'] = (R56_UPLOAD_SCRIPT, _prior_upload_digest)
BRIDGE_URLS['upload'] = '/maimi/web/upload.js'
BRIDGE_URLS['image'] = '/maimi/web/image.js'
# Stable endpoints also work across rolling versions; only exact versioned requests can be cached.
BRIDGE_URLS.update({name:web_login_entry.program_url(name,body) for name,body in BRIDGE_PROGRAMS.items()})
# Compose the four programs currently served by the web gateway, in native bootstrap order.
# Legacy bridge URLs remain available to open tabs across rolling releases.
WORKSPACE_PROGRAM = "\n;\n".join(BRIDGE_PROGRAMS[name] for name in ("upload", "session", "image", "files"))
# Keep immutable programs from both sides of this rolling upgrade available.
# The frozen previous session component is small; the other large programs are shared.
import gzip as _gzip
_prior_session_js = _gzip.decompress(Path(__file__).with_name('web_prior_session.js.gz').read_bytes()).decode('utf8')
_prior_programs = {**BRIDGE_PROGRAMS, 'session':_prior_session_js}
_PRIOR_WORKSPACE_PROGRAM = "\n;\n".join(_prior_programs[name] for name in ("upload","session","image","files"))
_timing_v1 = json.loads(_gzip.decompress(Path(__file__).with_name('web_timing_v1.json.gz').read_bytes()))
_v1_programs = {**BRIDGE_PROGRAMS, 'session':_timing_v1['session']}
_V1_WORKSPACE_PROGRAM = "\n;\n".join([*(_v1_programs[k] for k in ("upload","session","image","files")), _timing_v1['editor']])
_V1_WORKSPACE_DIGEST = hashlib.sha256(_V1_WORKSPACE_PROGRAM.encode()).hexdigest()
_V1_WORKSPACE_URL = '/maimi/web/static/' + _V1_WORKSPACE_DIGEST + '-workspace.js'
BRIDGE_ASSETS[_V1_WORKSPACE_URL] = (_V1_WORKSPACE_PROGRAM, _V1_WORKSPACE_DIGEST)
# Some deployments prefix the session component with their entry timing script.
# Preserve the exact prior bundle advertised by those gateways as well.
_session_file = Path(__file__).with_name('cloud_session.js').read_text(encoding='utf8')
if not BRIDGE_PROGRAMS['session'].endswith(_session_file):
    raise ValueError('Unrecognized session program composition')
_session_prefix = BRIDGE_PROGRAMS['session'].removesuffix(_session_file)
_site_v1 = {**_v1_programs, 'session':_session_prefix + _timing_v1['session']}
_SITE_V1_PROGRAM = "\n;\n".join([*(_site_v1[k] for k in ("upload","session","image","files")), _timing_v1['editor']])
_SITE_V1_BYTES = _SITE_V1_PROGRAM.encode()
_SITE_V1_DIGEST = hashlib.sha256(_SITE_V1_BYTES).hexdigest()
_SITE_V1_URL = '/maimi/web/static/' + _SITE_V1_DIGEST + '-workspace.js'
BRIDGE_ASSETS[_SITE_V1_URL] = (_SITE_V1_PROGRAM, _SITE_V1_DIGEST)
WORKSPACE_PROGRAM += "\n;\n" + _JOURNEY + _WORKSPACE_DRAFT + "\n;\n" + Path(__file__).with_name('browser_editor_timing.js').read_text(encoding='utf8')
WORKSPACE_BYTES = WORKSPACE_PROGRAM.encode("utf-8")
WORKSPACE_DIGEST = hashlib.sha256(WORKSPACE_BYTES).hexdigest()
WORKSPACE_URL = "/maimi/web/static/" + WORKSPACE_DIGEST + "-workspace.js"
import gzip as _gzip
WORKSPACE_GZIP = _gzip.compress(WORKSPACE_BYTES, compresslevel=6, mtime=0)
BRIDGE_ASSETS[WORKSPACE_URL] = (WORKSPACE_PROGRAM, WORKSPACE_DIGEST)
_PRIOR_WORKSPACE_DIGEST = hashlib.sha256(_PRIOR_WORKSPACE_PROGRAM.encode()).hexdigest()
_PRIOR_WORKSPACE_URL = '/maimi/web/static/' + _PRIOR_WORKSPACE_DIGEST + '-workspace.js'
BRIDGE_ASSETS[_PRIOR_WORKSPACE_URL] = (_PRIOR_WORKSPACE_PROGRAM, _PRIOR_WORKSPACE_DIGEST)
# Preserve both immutable programs previously advertised to already-open tabs.
_previous_timing = json.loads(_gzip.decompress(Path(__file__).with_name('web_timing_r4.json.gz').read_bytes()))
_previous_programs = {**BRIDGE_PROGRAMS, 'session':_session_prefix + _previous_timing['session']}
_previous_workspace = "\n;\n".join([*(_previous_programs[k] for k in ("upload","session","image","files")), _previous_timing['editor']])
# During a two-stage rollout, serve the previous session and workspace
# by their original immutable URLs until both nodes can serve the new URLs.
_timing_132 = json.loads(_gzip.decompress(Path(__file__).with_name('web_timing_132.json.gz').read_bytes()))
_timing_134 = json.loads(_gzip.decompress(Path(__file__).with_name('web_timing_134.json.gz').read_bytes()))
_session_130 = _session_prefix + Path(__file__).with_name('cloud_session_legacy.js').read_text(encoding='utf8')
_session_132 = _session_prefix + _timing_132['session']
_legacy_session = _session_prefix + _timing_134['session']
def _workspace_with_session(script, timing=_timing_132):
    return "\n;\n".join((BRIDGE_PROGRAMS['upload'], script, BRIDGE_PROGRAMS['image'],
                          BRIDGE_PROGRAMS['files'], timing['editor']))
_legacy_workspace = _workspace_with_session(_legacy_session, _timing_134)
# 201 is still served by the peer during a rolling change. Keep the old
# immutable URLs byte-exact, including the old session and editor pair.
_timing_201 = json.loads(Path(__file__).with_name('web_timing_201.json').read_bytes())
_session_201 = _session_prefix + _timing_201['session']
_workspace_201 = _workspace_with_session(_session_201, _timing_201)
_WORKSPACE_201_URL = '/maimi/web/static/' + hashlib.sha256(_workspace_201.encode()).hexdigest() + '-workspace.js'
_R4_REPRESENTATIONS = {}
for _kind, _text in (('workspace', _workspace_201), ('session', _session_201),
                     ('workspace', _previous_workspace), ('session', _previous_programs['session']),
                     ('workspace', _workspace_with_session(_session_130)), ('session', _session_130),
                     ('workspace', _workspace_with_session(_session_132)), ('session', _session_132),
                     ('workspace', _legacy_workspace), ('session', _legacy_session), ('session', BRIDGE_PROGRAMS['session'])):
    _raw = _text.encode()
    _hash = hashlib.sha256(_raw).hexdigest()
    _url = f'/maimi/web/static/{_hash}-{_kind}.js'
    _R4_REPRESENTATIONS[_url] = (_raw, _gzip.compress(_raw, mtime=0), _hash)
    BRIDGE_ASSETS[_url] = (_text, _hash)
_LEGACY_WORKSPACE_URL = '/maimi/web/static/' + hashlib.sha256(_legacy_workspace.encode()).hexdigest() + '-workspace.js'
_ACTIVE_WORKSPACE_URL = {'1': _LEGACY_WORKSPACE_URL, '201': _WORKSPACE_201_URL}.get(
    os.getenv('MAIMI_WEB_USE_PRIOR_PROGRAM'), WORKSPACE_URL)


_PRIOR_WORKSPACE_BYTES = _PRIOR_WORKSPACE_PROGRAM.encode()
_PRIOR_WORKSPACE_GZIP = _gzip.compress(_PRIOR_WORKSPACE_BYTES, compresslevel=6, mtime=0)
_V1_WORKSPACE_BYTES = _V1_WORKSPACE_PROGRAM.encode()
_V1_WORKSPACE_GZIP = _gzip.compress(_V1_WORKSPACE_BYTES, compresslevel=6, mtime=0)
_SITE_V1_GZIP = _V1_WORKSPACE_GZIP if _SITE_V1_URL == _V1_WORKSPACE_URL else _gzip.compress(_SITE_V1_BYTES, compresslevel=6, mtime=0)

def workspace_script(request):
    from .portal_assets import accepts_gzip
    compressed = accepts_gzip(request.headers.get("accept-encoding", "")) and "range" not in request.headers
    if request.url.path in _R4_REPRESENTATIONS:
        raw, zipped, digest = _R4_REPRESENTATIONS[request.url.path]
        data = zipped if compressed else raw
    elif request.url.path == _PRIOR_WORKSPACE_URL:
        data = _PRIOR_WORKSPACE_GZIP if compressed else _PRIOR_WORKSPACE_BYTES
        digest = _PRIOR_WORKSPACE_DIGEST
    elif request.url.path == _V1_WORKSPACE_URL:
        data = _V1_WORKSPACE_GZIP if compressed else _V1_WORKSPACE_BYTES
        digest = _V1_WORKSPACE_DIGEST
    elif request.url.path == _SITE_V1_URL:
        data = _SITE_V1_GZIP if compressed else _SITE_V1_BYTES
        digest = _SITE_V1_DIGEST
    else:
        data = WORKSPACE_GZIP if compressed else WORKSPACE_BYTES
        digest = WORKSPACE_DIGEST
    etag = 'W/"' + digest + '"'
    headers = {"Cache-Control": "private, max-age=31536000, immutable", "Vary": "Accept-Encoding",
               "ETag": etag, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
    validators = {tag.strip().removeprefix("W/") for tag in request.headers.get("if-none-match", "").split(",")}
    if "*" in validators or etag[2:] in validators:
        return Response(status_code=304, headers=headers)
    headers["Content-Length"] = str(len(data))
    if compressed:
        headers["Content-Encoding"] = "gzip"
    return Response(data if request.method == "GET" else b"", media_type="text/javascript", headers=headers)

ENTRY_PROGRAM_URL=web_login_entry.program_url('entry',WEB_SCRIPTS['entry_script'])
PUBLIC_WEB_PATHS=PUBLIC_WEB_PATHS|{'/maimi/confidential'}|frozenset(COSMIC_ASSETS)|frozenset(BRIDGE_ASSETS)|{web_idle.PROGRAM_URL}
@method_routes(router, '/maimi/web/static/{name}',methods=['GET','HEAD'])
async def fixed_bridge(request:Request,name:str):
    item=BRIDGE_ASSETS.get(request.url.path)
    if item is None or request.url.query:return Response(status_code=404,headers={'Cache-Control':'no-store'})
    if request.url.path in _R4_REPRESENTATIONS or request.url.path in (WORKSPACE_URL, _PRIOR_WORKSPACE_URL, _V1_WORKSPACE_URL, _SITE_V1_URL):
        return workspace_script(request)
    body,digest=item
    return Response(body if request.method=='GET' else b'',media_type='text/javascript',headers={
        'Content-Length':str(len(body.encode('utf-8'))),
        'Cache-Control':'private, max-age=31536000, immutable',
        'ETag':'"'+digest+'"','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'})

NATIVE_ROOT_PREFIXES=('/api/','/plugins/','/assets/','/ext/')
HEADERS={**cloud.HEADERS,'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY'}
WEB_STATE={'mode':'cloud','client':'web','cloud':{'name':'云端工作区','pinned':True,'deletable':False,'manual':False}}

@router.head('/maimi/web/', include_in_schema=False)
async def entry_head(request: Request):
    page = await entry(request)
    return HTMLResponse(content=b'', status_code=page.status_code, headers=dict(page.headers))

def _draft_binding(request, nonce=None):
    # An admission document is public. Bind it to the presenting browser
    # cookie without looking up an account or exposing the cookie to JS.
    sid = request.cookies.get(iam.SESSION_COOKIE, '')
    if _ACTIVE_WORKSPACE_URL != WORKSPACE_URL or not re.fullmatch(r'[a-zA-Z0-9_-]{43}', sid):
        return ''
    nonce = nonce or secrets.token_hex(12)
    proof = hmac.digest(sid.encode(), b'maimi-draft-page-v1:' + nonce.encode(), 'sha256')
    return nonce + proof.hex()


@router.get('/maimi/web/')
async def entry(request:Request):
    auto_login=request.cookies.get('megmeet_web_signed_out') != '1'
    if not request.cookies.get(iam.SESSION_COOKIE) and not request.url.query:
        return web_login_entry.signed_out_view(auto_login,HEADERS)
    preload = '<link rel="preload" as="script" fetchpriority="low" href="' + _ACTIVE_WORKSPACE_URL + '">'
    html=WAITING_HTML.replace('__AUTO_LOGIN__','true' if auto_login else 'false').replace('__PRELOAD__',preload)
    # During a rolling change all replicas must serve the receiving workspace
    # and validate draft keys before any waiting page offers a new handoff.
    # Keep reception and the key endpoint live when draining in reverse.
    if os.getenv('MAIMI_WEB_DRAFT_RECEIVE_ONLY') != '1':
        html=html.replace('<html ', '<html data-maimi-draft="' + _draft_binding(request) + '" ', 1)
    html = html.replace('<meta name="theme-color" content="#040815">', '<meta name="theme-color" content="#edf4e9">', 1)
    # Fetch admission first; execute asynchronously after its controls have
    # been parsed. Slow decorative styles must not gate the signed-in POST.
    boot = '<script src="/maimi/web/entry.js" defer></script>'
    if boot in html:
        html = html.replace(boot, '', 1)
        html = html.replace('<head>', '<head><link rel="preload" as="script" fetchpriority="high" href="'+ENTRY_PROGRAM_URL+'">', 1)
        html = html.replace('</body>', '<script async fetchpriority="high" src="'+ENTRY_PROGRAM_URL+'"></script></body>', 1)
    else:
        html = html.replace('src="/maimi/web/entry.js"', 'src="'+ENTRY_PROGRAM_URL+'"', 1)
    # Fetch only cacheable, public presentation files while the owner-bound
    # host starts. Never pre-open the host or speculate on authenticated URLs.
    if request.headers.get('save-data', '').lower() != 'on':
        hint = ('<link rel="prefetch" fetchpriority="low" href="/maimi/plugins/assets/entry.css">'
                '<link rel="prefetch" fetchpriority="low" href="' + web_idle.PROGRAM_URL + '">')
        html = html.replace('</head>', hint + '</head>', 1)
    html = version_links(html)
    return HTMLResponse(html,headers={**HEADERS,'Vary':'Save-Data','Content-Security-Policy':"default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'"})

@router.head('/maimi/web/entry.js', include_in_schema=False)
@router.get('/maimi/web/entry.js')
async def entry_script(request:Request):
    return web_login_entry.program_response(request,WEB_SCRIPTS['entry_script'],HEADERS)

@router.get(WEB_BRIDGE_PATH)
async def bridge_script(request:Request):
    # This fixed body is the only newly cacheable response. Runtime HTML,
    # cookies, session JSON, uploaded files and RPCs retain their own no-store.
    if request.url.query:
        return Response(status_code=404,headers=HEADERS)
    return Response(WEB_BRIDGE_BODY,media_type='text/javascript',headers={
        **{key:value for key,value in HEADERS.items() if key.lower()!='pragma'},
        'Cache-Control':'private, max-age=31536000, immutable',
        'ETag':'"'+WEB_BRIDGE_DIGEST+'"'})

@router.get('/v1/personal-cloud/web/session')
async def session(request:Request):
    actor=await cloud.actor_for(request)
    if 'x-maimi-draft' in request.headers:
        # Only an explicit handoff uses this branch. No plaintext, account
        # details, or bearer tokens travel in the draft request or response.
        tag = request.headers['x-maimi-draft']
        if (request.headers.get('authorization') or not re.fullmatch(r'[0-9a-f]{88}', tag)
                or not hmac.compare_digest(tag, _draft_binding(request, tag[:24]))):
            return Response(status_code=403, headers=HEADERS)
        key = hmac.digest(request.cookies[iam.SESSION_COOKIE].encode(), b'maimi-draft-key-v1', 'sha256')
        return JSONResponse({'key': base64.b64encode(key).decode()}, headers=HEADERS)
    from . import persistent_login
    response = JSONResponse({'user':actor.public(),'client':'web','mode':'cloud'},headers=HEADERS)
    return persistent_login.refresh_cookie(response, request, iam.IAMConfig.from_env().secure_cookie)

class _InlineScriptHasher(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self._in_inline = False
        self._chunks: list[str] = []
        self.hashes: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != 'script':
            return
        if any(k.lower() == 'src' for k, _ in attrs):
            self._in_inline = False
            return
        self._in_inline = True
        self._chunks = []

    def handle_data(self, data):
        if self._in_inline:
            self._chunks.append(data)

    def handle_endtag(self, tag):
        if tag.lower() != 'script' or not self._in_inline:
            return
        body = ''.join(self._chunks).replace('\r\n', '\n').replace('\r', '\n')
        if body:
            digest = base64.b64encode(hashlib.sha256(body.encode('utf-8')).digest()).decode('ascii')
            self.hashes.append(f"'sha256-{digest}'")
        self._in_inline = False
        self._chunks = []


def _chat_csp(html: str) -> str:
    parser = _InlineScriptHasher()
    parser.feed(html)
    parser.close()
    script_src = " ".join(["'self'", *dict.fromkeys(parser.hashes), "'unsafe-eval'"])
    return (
        f"default-src 'self'; script-src {script_src}; style-src 'self' 'unsafe-inline'; "
        "connect-src 'self' https: wss: blob: data:; worker-src 'self' blob:; "
        "img-src 'self' https: data: blob:; media-src 'self' https: blob: data:; "
        "font-src 'self' data: blob:; frame-src 'self' https: blob: data:; "
        "form-action 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )


@router.get('/maimi/web/chat')
async def chat(request:Request):
    try:
        upstream=await cloud.native_http(request,'')
    except iam.IAMFailure as exc:
        # A maintenance restart or idle release invalidates the Host, not the
        # employee login. Re-enter through the existing authenticated open flow.
        if exc.status==409 and exc.code=='personal_cloud_open_required':
            return RedirectResponse('/maimi/web/?recover=' + ('2' if request.query_params.get('recover') == '1' else '1'),status_code=303,headers=HEADERS)
        raise
    if upstream.status_code!=200 or 'text/html' not in upstream.headers.get('content-type',''):return upstream
    content=bytearray()
    async for chunk in upstream.body_iterator:
        content.extend(chunk if isinstance(chunk,bytes) else chunk.encode())
        if len(content)>2*1024*1024:raise iam.IAMFailure(502,'native_index_invalid')
    if upstream.background:await upstream.background()
    html=content.decode('utf8')
    if '</head>' not in html:raise iam.IAMFailure(502,'native_index_invalid')
    # DSH 0.1.7 renders <base href="./"> and relative frontend assets.
    # This HTML is served at /maimi/web/chat; its native API/assets live at
    # the authenticated origin root. Fix the base before any asset is parsed.
    bases=re.findall(r'<base\b[^>]*>',html,flags=re.I)
    if bases:
        if len(bases)!=1 or bases[0] not in ('<base href="./">','<base href="/">'):
            raise iam.IAMFailure(502,'native_index_invalid')
        html=html.replace(bases[0],'<base href="/">',1)
    else:
        html,count=re.subn(r'<head(?:\s[^>]*)?>',lambda match:match.group(0)+'<base href="/">',html,count=1,flags=re.I)
        if count!=1:raise iam.IAMFailure(502,'native_index_invalid')
    from .web_identity import chat_document
    html = chat_document(credential_manifest(html))
    html = re.sub(r'<html\b', '<html data-maimi-web data-maimi-draft="' + _draft_binding(request) + '"', html, count=1, flags=re.I)
    html = html.replace('</head>', version_links('<link rel="stylesheet" href="/maimi/plugins/assets/entry.css">')+'</head>', 1)
    html = html.replace('</head>', '<script defer src="'+web_idle.PROGRAM_URL+'"></script></head>', 1)
    # Install the standard upload adapter before native transport creation.
    html = html.replace('</head>', '<script src="' + _ACTIVE_WORKSPACE_URL + '"></script></head>', 1)
    # Validate the ordinary route before its image bridge can upload prompt parts.
    return HTMLResponse(html,headers={**HEADERS,'Content-Security-Policy':_chat_csp(html),**{
        key:value for key,value in upstream.headers.items() if key.lower()=='server-timing'}})

@router.head('/maimi/web/upload.js', include_in_schema=False)
@router.get('/maimi/web/upload.js')
async def upload_script(request:Request):
    # DSH selects this supported transport hook before Cordis boots. The gateway
    # must see filename/size in the browser's original HTTPS request, not merely
    # on a later internal proxy hop. Gateway unwraps the standard file part;
    # native storage and the original DSH receipt remain unchanged.
    return web_login_entry.program_response(request,UPLOAD_SCRIPT,HEADERS)

@router.head('/maimi/web/session.js', include_in_schema=False)
@router.get('/maimi/web/session.js')
async def session_script(request:Request):
    # Logout is local to this web session. Never follow IAM's global logout URL,
    # which could also invalidate the independently authorized desktop client.
    return web_login_entry.program_response(request,WEB_SCRIPTS['session_script'],HEADERS)

@router.head('/maimi/web/image.js', include_in_schema=False)
@router.get('/maimi/web/image.js')
async def image_script(request:Request):
    # DSH alpha.2 images otherwise travel inside base64 prompt JSON, bypassing
    # file-upload inspection. Adapt only its pinned unary prompt wire envelope;
    # native image validation, admission, storage, and draft UI stay in DSH.
    return web_login_entry.program_response(request,WEB_SCRIPTS['image_script'],HEADERS)

@router.websocket('/api/remote.mux')
async def websocket(socket:WebSocket):
    await cloud.native_ws(socket)

@method_routes(router, '/api/{path:path}',methods=['GET','POST','PUT','PATCH','DELETE','HEAD'])
async def api(request:Request,path:str):
    if request.method=='POST' and path in ('officeToPdf/render', 'officeKit/render'):return await render_preview(request)
    return await cloud.native_http(request,'api/'+path)
@method_routes(router, '/plugins/{path:path}',methods=['GET','HEAD'])
async def plugins(request:Request,path:str):return await cloud.native_http(request,'plugins/'+path)
@method_routes(router, '/assets/{path:path}',methods=['GET','HEAD'])
async def assets(request:Request,path:str):return await cloud.native_http(request,'assets/'+path)
@method_routes(router, '/ext/{path:path}',methods=['GET','POST','PUT','PATCH','DELETE','HEAD'])
async def extensions(request:Request,path:str):return await cloud.native_http(request,'ext/'+path)
@router.get('/manifest.webmanifest')
async def manifest(request:Request):
    from .web_identity import manifest_response
    await cloud.actor_for(request)
    return manifest_response()
@router.get('/favicon.svg')
async def favicon(request:Request):
    return await cloud.native_install_icon(request)

@router.get('/__megmeet/desktop/workspace')
async def workspace(request:Request):
    await cloud.actor_for(request)
    return JSONResponse(WEB_STATE,headers=HEADERS)

@router.get('/__megmeet/desktop/session')
async def desktop_session(request:Request):
    actor=await cloud.actor_for(request)
    _,expires=await cloud.issue_lease(request,actor)
    return JSONResponse({'user':actor.public(),'mode':'cloud','client':'web','expiresAt':int(expires*1000)},headers=HEADERS)

@router.post('/__megmeet/desktop/local/open')
async def no_local(request:Request):
    await cloud.actor_for(request)
    raise iam.IAMFailure(403,'web_personal_cloud_only')

@router.post('/__megmeet/desktop/cloud/open')
async def open_cloud(request:Request):
    response=await cloud.open_workspace(request)
    return response if response.status_code!=200 else JSONResponse(WEB_STATE,headers=HEADERS)

@method_routes(router, '/__megmeet/desktop/models{suffix:path}',methods=['GET','POST'])
async def models(request:Request,suffix:str):
    if suffix=='/refresh' and request.method=='POST':return await cloud.refresh_models(request)
    if suffix=='' and request.method=='GET':
        actor=await cloud.actor_for(request)
        value=await cloud.model.web_models(cloud.model.get_broker(),actor)
        preferred=cloud.model.public_default(value)
        return JSONResponse({'models':value['data'],'defaultModel':preferred,
            'preferredAvailable':preferred is not None,'notice':''},headers=HEADERS)
    raise iam.IAMFailure(404,'not_found')

@method_routes(router, '/__megmeet/tools/{path:path}',methods=['GET','POST'])
async def tools(request:Request,path:str):
    methods={'catalog':'GET','state':'GET','selection':'POST','confirm':'POST','stop':'POST',
             'invoke':'POST','cancel-job':'POST','form-ticket':'POST','secure-form':'POST'}
    if path not in methods:raise iam.IAMFailure(404,'not_found')
    if request.method!=methods[path]:raise iam.IAMFailure(405,'method_not_allowed')
    return await cloud.native_http(request,'__megmeet/tools/'+path)

def enterprise_target(method,path,query):
    if '%' in path or '#' in path:raise iam.IAMFailure(404,'not_found')
    if method=='GET' and path=='plugins' and not query:return '/v1/plugins/catalog'
    if method=='GET' and path=='personal-cloud/history/trash' and re.fullmatch(r'(?:page=\d{1,5})?',query):return '/v1/'+path
    if method=='POST' and path in {'personal-cloud/history/restore','plugins/uploads','plugins/tasks'} and not query:return '/v1/'+path
    if method=='GET' and path=='plugins/results' and re.fullmatch(r'native_session_id=(?:session-)?[a-fA-F0-9-]{36}&location=cloud',query):return '/v1/'+path
    if path.startswith('connectors/') and re.fullmatch(r'connectors/[a-zA-Z0-9_/-]{1,160}',path):return '/v1/'+path
    raise iam.IAMFailure(404,'not_found')

@method_routes(router, '/__megmeet/enterprise/{path:path}',methods=['GET','POST'])
async def enterprise(request:Request,path:str):
    await cloud.actor_for(request)
    target=enterprise_target(request.method,path,request.url.query)
    body=bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body)>512*1024:raise iam.IAMFailure(413,'enterprise_request_too_large')
    # Dispatch to the actual registered Gateway endpoint; keep its Pydantic,
    # employee ACL, request origin and task/attachment authorization checks.
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=request.app),base_url=iam.IAMConfig.from_env().public_origin) as client:
        response=await client.request(request.method,target+('?' + request.url.query if request.url.query else ''),
            headers={k:v for k,v in request.headers.items() if k.lower() in {'cookie','origin','content-type'}},content=bytes(body))
    return Response(response.content,status_code=response.status_code,media_type=response.headers.get('content-type'),headers=HEADERS)
