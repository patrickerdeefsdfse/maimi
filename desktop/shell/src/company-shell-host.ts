/** Company boundary for the unmodified native desktop window/backend controller. */
import {join} from 'node:path'
import {pathToFileURL} from 'node:url'
import {app,shell,safeStorage} from 'electron'
import {DesktopHostUncleanExitError, type DesktopHostReady, type DesktopQuitInspection} from './host-process.ts'

type AuthorizedDrag = {path:string;size:number;sha256:string} | null;
interface CompanySession extends DesktopHostReady {
 readonly desktopCookie:string
 resolveDragResource(address:string,signal?:AbortSignal):Promise<AuthorizedDrag>
 stop():Promise<boolean>
 selfCheck():Promise<string>
 inspectQuit():Promise<DesktopQuitInspection>
 updateTasks(action:'inspect'|'lock'|'unlock'):Promise<boolean>
 hasCompanySession():boolean
 signOut():Promise<boolean>
 blockResume():Promise<void>
 deviceStatus():{remembered:boolean;storageAvailable:boolean;pendingRevocation:boolean}
}
export type CompanyCatalogProblem='empty'|'denied'|'unavailable'
export type CompanyCatalogAction='retry-models'|'switch-account'|'expired'|'cancelled'
type BrowserOffer={verificationCode:string; expiresAt:number; signal:AbortSignal; canReopen:boolean}
type GatewayCheck = { result: Promise<boolean | undefined>; cancel: () => void }
interface CompanyAdapter {
 prepareCompanyGateway(signal:AbortSignal): Promise<boolean | undefined>
 signInAndStartCompanyNativeSession(options:{
  gatewayCheck?:Promise<boolean | undefined>
  runtimeRoot:string;stateRoot:string;safeStorage:typeof safeStorage;primaryRuntime?:string
  packageManager?:{pnpm:string;nodeBin:string};signal:AbortSignal;onFailure:(error:Error)=>void
  onProfileReady?:((profile:string)=>void)|undefined
  onAuthenticated?:(()=>void)|undefined
  onStatus?:((stage:string)=>void)|undefined
  onCatalogProblem:(problem:CompanyCatalogProblem,expiresAt:number)=>Promise<CompanyCatalogAction>
  openBrowser:(url:string,details:BrowserOffer)=>Promise<void | ((wake:()=>void)=>()=>void)>
 }):Promise<CompanySession>
}

/** Fixed at build time. This candidate never joins the official account/update channel. */
export const COMPANY_CANDIDATE=true

export class CompanyNativeDesktopHost {
 // Import the adapter once while the shell reads settings and opens the login
 // page. Only start() may restore a session, open a profile or launch a host.
 private static adapter:Promise<CompanyAdapter>|undefined
 private static loadAdapter():Promise<CompanyAdapter>{
  const entry=pathToFileURL(join(app.getAppPath(),'maimi','company-desktop-session.mjs')).href
  return this.adapter??=import(entry) as Promise<CompanyAdapter>
 }
 static preload():void {
  void this.loadAdapter().catch(()=>{this.adapter=undefined})
 }
 static beginGatewayCheck():GatewayCheck {
  const controller=new AbortController()
  const cancel=()=>controller.abort()
  app.once('will-quit',cancel)
  const result=this.loadAdapter().then(adapter=>{
   controller.signal.throwIfAborted()
   return adapter.prepareCompanyGateway(controller.signal)
  }).finally(()=>{app.off('will-quit',cancel)})
  // The page can fail to load before a Host adopts the pending check.
  // Its eventual consumer still receives the original failure unchanged.
  void result.catch(()=>{})
  return {result,cancel}
 }
 private operation:Promise<CompanySession>|undefined
 private active:CompanySession|undefined
 private browser:{code:string;expiresAt:number;open:()=>Promise<void>;busy:boolean;failed:boolean}|undefined
 private readonly abort=new AbortController()
 constructor(
  private readonly runtimeRoot:string, private readonly onFailure:(error:Error)=>void,
  private readonly confirmBrowser:(code:string,signal:AbortSignal,expiresAt:number)=>Promise<boolean>,
  private readonly primaryRuntime?:string, private readonly packageManager?:{pnpm:string;nodeBin:string},
  private readonly onProfileReady?:(profile:string)=>void, private readonly onAuthenticated?:()=>void,
  private readonly onCatalogProblem?:(problem:CompanyCatalogProblem,expiresAt:number,signal:AbortSignal)=>Promise<CompanyCatalogAction>,
  private readonly onStatus?:(stage:string)=>void,
 ){}
 // Never send the target or the gateway flow identifier through IPC. The
 // verified opener only exists for this confirmed, still-pending exchange.
 browserState(code:string|undefined) {
  const page=this.browser
  if(!page||page.code!==code||this.abort.signal.aborted)return undefined
  return {expiresAt:page.expiresAt,canReopen:!page.busy&&Date.now()<page.expiresAt,failed:page.failed}
 }
 async reopenBrowser(code:string):Promise<'opened'|'failed'|'ended'|'busy'> {
  const page=this.browser
  if(!page||page.code!==code||Date.now()>=page.expiresAt||this.abort.signal.aborted)return 'ended'
  if(page.busy)return 'busy'
  page.busy=true
  try {await page.open();page.failed=false}
  catch {page.failed=true}
  finally {page.busy=false}
  if(this.browser!==page||Date.now()>=page.expiresAt)return 'ended'
  return page.failed?'failed':'opened'
 }
 async start(check?:GatewayCheck):Promise<DesktopHostReady & {readonly desktopCookie:string}>{
  if(check){
   if(this.abort.signal.aborted)check.cancel()
   else this.abort.signal.addEventListener('abort',check.cancel,{once:true})
  }
  const adapter=await CompanyNativeDesktopHost.loadAdapter()
  this.operation??=adapter.signInAndStartCompanyNativeSession({
   ...(check?{gatewayCheck:check.result}:{}),
   runtimeRoot:this.runtimeRoot,stateRoot:join(app.getPath('userData'),'native-company-state'),safeStorage,...(this.primaryRuntime===undefined?{}:{primaryRuntime:this.primaryRuntime}),...(this.packageManager===undefined?{}:{packageManager:this.packageManager}),signal:this.abort.signal,onFailure:this.onFailure,onProfileReady:this.onProfileReady,onAuthenticated:this.onAuthenticated,
   onStatus:this.onStatus,
   onCatalogProblem:(problem,expiresAt)=>this.onCatalogProblem?.(problem,expiresAt,this.abort.signal)??Promise.resolve<CompanyCatalogAction>('cancelled'),
   openBrowser:async(url,details)=>{
    const parsed=new URL(url)
    const code=details?.verificationCode??''
    if(parsed.origin!=='https://desktop-gateway.example.invalid'||parsed.username||parsed.password||parsed.hash||parsed.pathname!=='/v1/desktop/auth/authorize'||!/^[A-F0-9]{4}-[A-F0-9]{4}$/.test(code)||!Number.isFinite(details.expiresAt))throw Error('COMPANY_AUTH_URL_INVALID')
    const {expiresAt,signal}=details
    signal.throwIfAborted()
    if(!await this.confirmBrowser(code,signal,expiresAt)){this.abort.abort();throw Error('COMPANY_LOGIN_CANCELLED')}
    signal.throwIfAborted()
    if(Date.now()>=expiresAt)throw Error('COMPANY_LOGIN_EXPIRED')
    if(details.canReopen===true) {
     const page={code,expiresAt,open:()=>shell.openExternal(parsed.href),busy:false,failed:false}
     this.browser=page
     signal.addEventListener('abort',()=>{if(this.browser===page)this.browser=undefined},{once:true})
     await this.reopenBrowser(code)
    } else {
     try {await shell.openExternal(parsed.href)}
     catch {throw Error('COMPANY_BROWSER_UNAVAILABLE')}
    }
    signal.throwIfAborted()
    this.onStatus?.('browser-waiting')
    // A return from the system browser can wake a pending exchange once.
    // The gateway alone decides whether sign-in has succeeded.
    return (wake:()=>void)=>{
     app.once('browser-window-focus',wake)
     return ()=>{app.off('browser-window-focus',wake)}
    }
   },
  })
  this.active=await this.operation
  this.abort.signal.throwIfAborted()
  return {url:this.active.url,desktopCookie:this.active.desktopCookie,injections:this.active.injections}
 }
 static async selfCheck(host?:CompanyNativeDesktopHost):Promise<string>{
  if(host?.active)return host.active.selfCheck()
  const url=pathToFileURL(join(app.getAppPath(),'maimi','employee-self-check.mjs')).href
  const module=await import(url) as {desktopSelfCheck:()=>Promise<string>}
  return module.desktopSelfCheck()
 }
 async stop(requireCleanStop=false):Promise<void>{
  this.abort.abort()
  const session=await this.operation?.catch(()=>undefined)
  try {
   if(session && !await session.stop() && requireCleanStop)throw new DesktopHostUncleanExitError('Company Host exited without a clean shutdown.')
  } finally {this.active=undefined}
 }
 async blockResume():Promise<void>{const session=await this.operation;if(!session)throw Error('COMPANY_SESSION_NOT_READY');await session.blockResume()}
 async signOut():Promise<boolean>{this.abort.abort();const session=await this.operation?.catch(()=>undefined);try{return session?await session.signOut():true}finally{this.active=undefined}}
 async resolveDragResource(address:string,signal?:AbortSignal):Promise<AuthorizedDrag>{
  if(!this.active)throw Error('COMPANY_HOST_NOT_READY');
  return this.active.resolveDragResource(address,signal);
 }
 async inspectQuit():Promise<DesktopQuitInspection>{if(!this.active)throw Error('COMPANY_HOST_NOT_READY');return this.active.inspectQuit()}
 async updateTasks(action:'inspect'|'lock'|'unlock'):Promise<boolean>{if(!this.active)throw Error('COMPANY_HOST_NOT_READY');return this.active.updateTasks(action)}
}
