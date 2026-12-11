import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,readdir,unlink,rmdir,writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {createDistributionSync} from '../shell/maimi/distributed-sync.mjs';
import {createWpsCheck} from '../shell/maimi/employee-self-check.mjs';

test('a corrupt plugin ledger is isolated and invalid packages back off per release',async t=>{
  const home=await mkdtemp(join(tmpdir(),'maimi-ledger-'));
  t.after(async()=>{for(const entry of await readdir(home))await unlink(join(home,entry));await rmdir(home);});
  const ledger=join(home,'company-plugin-receipts.v1.json');
  await writeFile(ledger,'{"partial":');
  let clock=1_800_000_000_000,downloads=0,version='1.0.0';
  const receipts=[];
  const sync=createDistributionSync({home,runtimeRoot:home,gatewayOrigin:'http://127.0.0.1:9',testOnly:true,
    now:()=>clock,getAuthorization:()=>({token:'fixture',expiresAt:clock+60000}),
    apply:async action=>assert.equal(action.action,'remove'),
    fetchImpl:async (address,options)=>{
      const row={plugin_key:'sample',version,kind:'skill',name:'Sample',description:'Example',
        sha256:(version==='1.0.0'?'a':'b').repeat(64),package_url:'/v1/plugins/distribution/sample/'+version+'/package?client=desktop'};
      if(address.endsWith('/distribution?client=desktop'))return Response.json({items:[row]});
      if(address.endsWith('/receipt')){receipts.push(JSON.parse(options.body));return Response.json({});}
      downloads++; return new Response('invalid');
    }
  });
  t.after(()=>sync.stop());
  await sync.refresh();
  const files=await readdir(home);
  assert.equal(await readFile(join(home,files.find(f=>f.endsWith('.corrupt'))),'utf8'),'{"partial":');
  assert.equal(JSON.parse(await readFile(ledger)).schema,1);
  assert.equal(downloads,1);
  assert.deepEqual(receipts.map(r=>r.status),['failed']);
  clock+=60_000;await sync.refresh();assert.equal(downloads,1);
  clock+=60_000;await sync.refresh();assert.equal(downloads,2);
  version='1.1.0';await sync.refresh();assert.equal(downloads,3);
  assert.deepEqual(receipts.map(r=>r.status),['failed','removed','failed']);
});
test('a WPS inspection that rejects after timeout is observed, then retried',async()=>{
  let reject,attempts=0;
  const probe=createWpsCheck(()=>++attempts===1?new Promise((_,no)=>{reject=no;}):true,1);
  assert.equal(await probe(),'loading');
  reject(Error('directory unavailable'));
  await new Promise(resolve=>setTimeout(resolve,10));
  await assert.rejects(probe(),/directory unavailable/);
  assert.equal(await probe(),true);
});
