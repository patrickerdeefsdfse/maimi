// Cordis exports FiberState as a compile-time enum. ACTIVE is its third value in the pinned runtime.
const ACTIVE=2;

export const PILOT_KEY='maimi-desktop-pilot';
// The approved raw ZIP must match the managed loader's release in the sealed DSH tree.
const PILOT_SHA256='4c5c3d918cbab721c2621cd3ea8fa3f9ddf061fb4b88ae5d28aef181cd1618c8';
export const isPilotRelease=row=>row?.plugin_key===PILOT_KEY && row.kind==='skill' &&
  row.version==='1.1.0' && row.sha256===PILOT_SHA256;

/** Each company release has its own disposable Cordis fiber, outside the user's DSH profile. */
export function createDistributedRuntime(ctx){
  const active=new Map();
  let cancelPilot;
  async function requirePilotReady(){
    if(closed)throw Error('COMPANY_PLUGIN_RUNTIME_STOPPED');
    const replies=[];
    // The loader must synchronously supply its readiness promise. A skill
    // registration alone does not prove the tools are available.
    ctx.emit?.('maimi/pilot-access',true,promise=>{
      if(typeof promise?.then==='function')replies.push(Promise.resolve(promise).catch(()=>false));
    });
    if(replies.length!==1)throw Error('COMPANY_PILOT_NOT_READY');
    let timer;
    try{
      const cancelled=new Promise(resolve=>{
        cancelPilot=()=>resolve(false);
        timer=setTimeout(cancelPilot,5000);
      });
      if(await Promise.race([replies[0],cancelled])!==true || closed)throw Error('COMPANY_PILOT_NOT_READY');
    }finally{clearTimeout(timer);cancelPilot=undefined;}
  }
  async function remove(key,digest){
    const previous=active.get(key);
    if(previous&&(!digest||previous.digest===digest)){
      if(key===PILOT_KEY)ctx.emit?.('maimi/pilot-access',false);
      await previous.fiber.dispose();
      active.delete(key);
    }
  }
  let pending=Promise.resolve(), closed=false;
  async function apply({action,row,content,code}){
    if(closed)throw Error('COMPANY_PLUGIN_RUNTIME_STOPPED');
    if(action==='remove'){await remove(row.plugin_key,row.sha256);return;}
    if(action!=='install')throw Error('COMPANY_PLUGIN_OPERATION_INVALID');
    const pilot=row.plugin_key===PILOT_KEY;
    if(pilot&&!isPilotRelease(row)){
      await remove(PILOT_KEY);
      throw Error('COMPANY_PILOT_RELEASE_INVALID');
    }
    const previous=active.get(row.plugin_key);
    if(previous?.digest===row.sha256)return;
    await remove(row.plugin_key);
    let plugin;
    if(row.kind==='skill'){
      const name='company-'+row.plugin_key;
      const existing=await ctx.skills.get(name);
      if(existing)throw Error('COMPANY_SKILL_NAME_IN_USE');
      const metadata={displayName:row.name,version:row.version};
      if(pilot)metadata.sha256=row.sha256; // Verified ZIP digest from decodePackage, not the skill text.
      plugin={name,inject:['skills'],apply(scoped){
        scoped.skills.register({name,description:row.name+' · '+row.description,source:'runtime',provider:'maimi-company',
          metadata,content});
      }};
    } else {
      // The gateway only distributes operator-approved native digests. No package manager, lifecycle scripts or external dependencies.
      const mod=await import('data:text/javascript;base64,'+Buffer.from(code,'utf8').toString('base64')+'#'+row.sha256);
      if(typeof mod.apply!=='function')throw Error('COMPANY_PLUGIN_ENTRY_INVALID');
      plugin=mod;
    }
    const fiber=ctx.plugin(plugin);
    try{
      const started=await fiber;
      if(started.state!==ACTIVE) throw Error('COMPANY_PLUGIN_NOT_ACTIVE');
      if(row.kind==='skill'){
        const skill=await ctx.skills.get('company-'+row.plugin_key);
        if(skill?.provider!=='maimi-company' || (pilot && (skill.source!=='runtime' ||
          skill.metadata?.version!==row.version || skill.metadata.sha256!==row.sha256))){
          throw Error('COMPANY_PLUGIN_NOT_VISIBLE');
        }
      }
      if(pilot)await requirePilotReady();
      active.set(row.plugin_key,{digest:row.sha256,fiber});
    }catch(e){
      if(pilot)ctx.emit?.('maimi/pilot-access',false);
      await fiber.dispose();
      throw e;
    }
  }
  return {
    execute(input){
      if(input.action==='remove' && isPilotRelease(input.row))cancelPilot?.();
      const next=pending.then(()=>apply(input));pending=next.catch(()=>{});return next;
    },
    async close(){closed=true;cancelPilot?.();await pending;for(const key of [...active.keys()])await remove(key);}
  };
}
