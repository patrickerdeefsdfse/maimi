// Standalone QA fixture used only with a synthetic /probe mount.
// Run 0.4.0-rc.1 or 0.4.0-rc.2 creation, RC.2 upgrade and restart,
// RC.1 rollback, then RC.2 re-upgrade in five fresh isolated containers.
import {randomUUID} from 'node:crypto';
import {setTimeout as delay} from 'node:timers/promises';
import fs from 'node:fs/promises';
import assert from 'node:assert/strict';
function reorderJson(v){
 if(!v||typeof v!=='object')return v;
 if(Array.isArray(v))return v.map(reorderJson);
 return Object.fromEntries(Object.keys(v).sort((a,b)=>b.localeCompare(a)).map(k=>[k,reorderJson(v[k])]));
}

export async function prepare(phase) {
  assert.ok(['rc2-create','rc1-create','rc2-upgrade','rc2-restart','rc1-rollback','rc2-reupgrade'].includes(phase));
  const prev=phase.endsWith('-create')?null:JSON.parse(await fs.readFile('/probe/state.json','utf8'));
  return {
    prev, phase, state:reorderJson(prev?.state??{}), rev:prev?.rev??0, history:new Map(prev?.history??[]),
    async observe(state) {
      assert.deepEqual(Object.keys(state.tables),['workspaces']);
      for(const item of Object.values(state.tables.workspaces)){
        assert.equal(item.path,'/workspace');assert.ok(!Object.hasOwn(item,'defaultEnvironmentId'));
      }
      await fs.appendFile('/probe/commits.jsonl',JSON.stringify(state)+'\n');
    },
    async run({rpc,child,read,history}) {
      const {state}=read();
      assert.equal(Object.keys(state.tables.workspaces).length,1);
      const [wid]=Object.keys(state.tables.workspaces);
      if(phase.startsWith('rc2-')){
       const envId=state.global._maimiWorkspaceV3.links[wid];
       const resources=[{kind:'dir',path:'/workspace'}];
       await assert.rejects(rpc('workspace/updateEnvironment',{request:{environmentId:envId,resources}}),/workspace\/cloud-fixed/);
       await assert.rejects(rpc('workspace/checkResources',{request:{resources}}),/workspace\/cloud-fixed/);
       console.log('FIXED_ROOT_OK');
      }
      if(prev){
       assert.equal(wid,prev.wid);
       assert.deepEqual(state.tables.workspaces[wid].sessionIds,prev.state.tables.workspaces[wid].sessionIds);
       assert.ok(JSON.stringify(await rpc('session/list',{_request:{}})).includes(prev.sid));
       const resume=await rpc('session/state',{request:{sessionId:prev.sid}});
       assert.ok(Number.isSafeInteger(resume.cursor));assert.equal(resume.running,false);
      }
      const sid=prev?.sid??(await rpc('session/create',{request:{workspaceId:wid}})).sessionId;
      assert.ok(sid);
      const oldSize=history.get(sid).events.length;
      const message={sessionId:sid,requestId:randomUUID(),mode:'queue',content:[{type:'text',text:'测试 '+phase}]};
      await rpc('session/prompt',{request:message});
      for(let i=0;i<150;i++){
        if(read().syntheticModelCalls>0&&JSON.stringify(history.get(sid).events.slice(oldSize)).includes('验收通过'))break;
        await delay(100);
      }
      assert.ok(read().syntheticModelCalls>0&&JSON.stringify(history.get(sid).events.slice(oldSize)).includes('验收通过'));
      await rpc('workspace/archiveSession',{request:{sessionId:sid}});
      assert.ok(read().state.global.archivedSessionIds.includes(sid));
      await rpc('workspace/unarchiveSession',{request:{sessionId:sid}});
      assert.ok(!read().state.global.archivedSessionIds.includes(sid));
      const closed=new Promise(r=>child.once('exit',r));
      child.kill('SIGTERM');assert.equal(await closed,0);
      const {rev,state:current}=read();
      assert.deepEqual(Object.keys(current.tables),['workspaces']);
      assert.equal(current.tables.workspaces[wid].path,'/workspace');
      assert.ok(current.tables.workspaces[wid].sessionIds.includes(sid));
      assert.ok(!current.tables.workspaces[wid].defaultEnvironmentId);
      const eid=current.global._maimiWorkspaceV3?.links[wid];
      if(phase.startsWith('rc2-')){
       assert.ok(eid); assert.equal(current.global._maimiWorkspaceV3.environments[eid].resources[0].path,'/workspace');
       if(prev?.eid)assert.equal(eid,prev.eid);
      }
      assert.ok(rev>(prev?.rev??0));
      await fs.writeFile('/probe/state.json',JSON.stringify({rev,state:current,wid,sid,eid,history:[...history]}));
      for(const {events} of history.values())assert.ok(events.every(e=>e.type!=='environment/change'));
      console.log('CROSS_REVISION_SESSION_OK',phase,rev,history.get(sid).events.length);
    }
  };
}
