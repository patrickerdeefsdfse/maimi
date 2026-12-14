import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
const {createRememberedStore}=require('./company-auth/remembered-store.cjs');
const {createDeviceSession}=require('./company-auth/device-session.cjs');

/** Main process only. Electron safeStorage never crosses the Host or renderer boundary.
 * A normal app close keeps the device proof; explicit sign-out revokes/blocks it.
 */
export function createCompanyDeviceLogin({directory,safeStorage,api,platform=process.platform}) {
 const store=createRememberedStore({directory,safeStorage,platform});
 const device=createDeviceSession({store,api});
 let stopped=false, oneSession=false;
 function canRemember() {
  // Only a local content error before any request permits the browser-only flow.
  // A pending rotation, a server error or an unsafe path must never enter it.
  store.checkPaths();
  if(!store.available())return false;
  try {store.read();return true;}
  catch(error) {
   if(['DEVICE_DECRYPTION_UNAVAILABLE','DEVICE_RECORD_INVALID'].includes(error.code))return false;
   throw error;
  }
 }
 return {
  status:()=>device.status(),
  blockResume(){store.block();device.cancel();},
  async authenticate({openBrowser,signal,onStatus=()=>{}}) {
   if(stopped)throw Error('COMPANY_DEVICE_LOGIN_STOPPED');
   signal?.throwIfAborted();
   oneSession=!canRemember();
   if(oneSession) {
    onStatus('暂时无法读取设备登录记录，请通过公司网页登录。本次不会保存登录。');
    return api.signIn(openBrowser,{signal,onStatus});
   }
   onStatus('正在恢复公司登录…');
   // Network/ambiguous failures deliberately propagate: do not replace a proof
   // whose rotation may already have committed on the server.
   const result=await device.restore({signal});
   signal?.throwIfAborted();
   if(result.status==='restored')return result.auth;
   if(!['absent','expired','denied'].includes(result.status))throw Error('COMPANY_DEVICE_RESTORE_INVALID');
   onStatus('请通过公司浏览器登录。');
   const login=await device.login(openBrowser,{signal,onStatus});
   return login.auth;
  },
  async signOut(auth) {
   // Leave an unreadable proof untouched. A later healthy startup will drain
   // its revocation before restoring anything when the user signed out here.
   if(oneSession) {
    store.block();device.cancel();
    try {await api.signOut(auth,{timeout:10000});return !device.status().pendingRevocation;}
    catch {return false;}
   }
   return device.forget(auth);
  },
  async stop(){stopped=true;await device.stop();},
 };
}
