// Run with the bundled Node on Windows. The argument is an installed resources directory.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {randomUUID} from 'node:crypto';
import {pathToFileURL} from 'node:url';

if(process.platform!=='win32'||!process.argv[2]) throw Error('Usage: node verify-native-profile.mjs <resources directory>');
const resources=fs.realpathSync(process.argv[2]);
const maimi=path.join(resources,'app','maimi');
const {prepareDesktopProfile}=await import(pathToFileURL(path.join(maimi,'profile-state.mjs')));
const {startNativeCompanyHost}=await import(pathToFileURL(path.join(maimi,'native-company-host.mjs')));
const parent=fs.realpathSync(os.tmpdir());
const home=fs.mkdtempSync(path.join(parent,'maimi-profile-qa-'));
const profileRoot=path.join(home,'desktop');
const priorCwd=process.cwd();
let host;
try{
  process.env.DSH_HOME=home;
  process.env.MAIMI_LOCAL_MODEL_TOKEN=randomUUID();
  process.chdir(home);
  prepareDesktopProfile({profileRoot,bundles:['@deepseek-ai/dsh-base','@deepseek-ai/dsh-web-app'],patch:[]});
  // The native Models page stores personal routes in this dictionary.
  fs.writeFileSync(path.join(profileRoot,'cordis.patch.yml'),JSON.stringify([{
    id:'llm-pi-ai',config:{providers:{'qa-personal':{api:'openai-completions',baseURL:'http://127.0.0.1:9/v1',
      apiKeyEnv:'QA_UNUSED',models:[{id:'fixture'}]}}},
  }]));
  host=await startNativeCompanyHost({runtimeRoot:path.join(resources,'app','dsh'),profileRoot,
    primaryRuntime:path.join(resources,'runtime','primary-runtime'),modelBase:'http://127.0.0.1:9/v1',modelId:'fixture'});
  const providers=host.ctx.get('llm').listProviders().map(row=>row.id);
  assert.ok(providers.includes('qa-personal')&&providers.includes('maimi-company'),'Personal and company models must coexist');
  const store=host.ctx.get('sessionPersistence');
  assert.equal(store.constructor.name,'SqliteSessionPersistence');
  const id='session-'+randomUUID(), query='maimiseed'+randomUUID().replaceAll('-','');
  const handle=await store.create({id,version:4,createdAt:Date.now(),isSeeded:false});
  try {
    await handle.append([{seq:0,time:Date.now(),type:'user/message',surfaceOp:'append',
      data:{id:'user-1',role:'user',source:{kind:'user'},content:[{type:'text',text:query}]}}]);
    await handle.flush();
  } finally { await handle.close(); }
  const hits=await host.ctx.get('sessionQuery').searchSessions({query});
  assert.ok(JSON.stringify(hits).includes(id),'Stored message must appear in the native full-text index');
  assert.ok(fs.existsSync(path.join(profileRoot,'session-search.sqlite')));
  console.log('PASS SQLite storage, full-text search and independent company/personal model routes');
}finally{
  await host?.shutdown.shutdown(0);
  process.chdir(priorCwd);
  if(path.dirname(fs.realpathSync(home))===parent) fs.rmSync(home,{recursive:true,force:true});
}
