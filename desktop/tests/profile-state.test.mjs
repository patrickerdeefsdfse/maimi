import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {prepareDesktopProfile} from '../shell/maimi/profile-state.mjs';
const fixture=()=>{const root=fs.mkdtempSync(path.join(os.tmpdir(),'maimi-profile-r104-'));return {root,profileRoot:path.join(root,'desktop')};};
test('new bundled options reach existing profiles once and respect employee removal',()=>{
 const f=fixture();
 try{
   const options={...f,bundles:['base','web'],patch:[]};
   prepareDesktopProfile(options);
   const manifest=path.join(f.profileRoot,'package.json');
   prepareDesktopProfile({...options,optionalBundles:['voice']});
   const pkg=JSON.parse(fs.readFileSync(manifest));
   assert.deepEqual(pkg.dsh.profile.bundles,['base','web','voice','@megmeet/desktop-defaults']);
   pkg.dsh.profile.bundles.splice(2,1,'personal-provider');
   fs.writeFileSync(manifest,JSON.stringify(pkg));
   prepareDesktopProfile({...options,optionalBundles:['voice','market']});
   assert.deepEqual(JSON.parse(fs.readFileSync(manifest)).dsh.profile.bundles,['base','web','personal-provider','market','@megmeet/desktop-defaults']);
 } finally {fs.rmSync(f.root,{recursive:true,force:true});}
});
test('relogin and software upgrade preserve custom plugins, settings and files',()=>{
  const f=fixture();
  try {
    const first=prepareDesktopProfile({...f,bundles:['base','web'],patch:[{id:'model',config:{port:1}}]});
    const manifest=path.join(f.profileRoot,'package.json');
    const pkg=JSON.parse(fs.readFileSync(manifest));
    pkg.dependencies['my-plugin']='1.2.3';pkg.dsh.profile.bundles.push('my-plugin');pkg.custom={keep:true};
    fs.writeFileSync(manifest,JSON.stringify(pkg));
    const original=fs.readFileSync(manifest);
    fs.writeFileSync(path.join(f.profileRoot,'cordis.patch.yml'),'# own settings\n[]\n');
    fs.writeFileSync(path.join(f.profileRoot,'node_modules','custom'),'user plugin');
    prepareDesktopProfile({...f,bundles:['base','web'],patch:[{id:'model',config:{port:2}}]});
    assert.deepEqual(fs.readFileSync(manifest),original);
    assert.equal(JSON.parse(fs.readFileSync(first.overlay))[0].config.port,2);
    prepareDesktopProfile({...f,bundles:['base','web','im'],patch:[]});
    const next=JSON.parse(fs.readFileSync(manifest));
    assert.deepEqual(next.dependencies,pkg.dependencies);assert.deepEqual(next.custom,pkg.custom);
    assert.deepEqual(next.dsh.profile.bundles,['base','web','@megmeet/desktop-defaults','my-plugin','im']);
    assert.equal(fs.readFileSync(path.join(f.profileRoot,'cordis.patch.yml'),'utf8'),'# own settings\n[]\n');
    assert.equal(fs.readFileSync(path.join(f.profileRoot,'node_modules','custom'),'utf8'),'user plugin');
  } finally {fs.rmSync(f.root,{recursive:true,force:true});}
});
test('unowned existing profile is refused without overwriting user data',()=>{
  const f=fixture();try{fs.mkdirSync(f.profileRoot);fs.writeFileSync(path.join(f.profileRoot,'package.json'),'original');
    assert.throws(()=>prepareDesktopProfile({...f,bundles:['base'],patch:[]}),/OWNER_MISSING/);
    assert.equal(fs.readFileSync(path.join(f.profileRoot,'package.json'),'utf8'),'original');
  }finally{fs.rmSync(f.root,{recursive:true,force:true});}
});
test('partial first creation resumes; linked managed directory is refused',()=>{
  const f=fixture();try{
    fs.mkdirSync(f.profileRoot);fs.writeFileSync(path.join(f.profileRoot,'.maimi-profile'),'maimi-persistent-desktop-profile/v1');
    const outside=path.join(f.root,'outside');fs.mkdirSync(outside);
    fs.symlinkSync(outside,path.join(f.profileRoot,'.maimi-managed'),'junction');
    assert.throws(()=>prepareDesktopProfile({...f,bundles:['base'],patch:[]}),/DIRECTORY_INVALID/);
    assert.deepEqual(fs.readdirSync(outside),[]);
  }finally{fs.rmSync(f.root,{recursive:true,force:true});}
});

test('the RC retires only the old bundled directory picker and leaves employee packages unchanged',()=>{
 const f=fixture();
 try {
   const legacy='@deepseek-ai/dsh-client-ui-environment';
   const args={...f,bundles:['base','web'],patch:[]};
   prepareDesktopProfile({...args,optionalBundles:[legacy,'employee-owned','voice']});
   const file=path.join(f.profileRoot,'package.json');
   const pkg=JSON.parse(fs.readFileSync(file));
   pkg.dependencies['employee-owned']='1.3.0';
   pkg.dsh.profile.bundles.push('third-party');
   fs.writeFileSync(file,JSON.stringify(pkg));
   const retiredOptionalBundles=[legacy,'third-party','employee-owned'];
   const upgrade={...args,optionalBundles:['voice'],retiredOptionalBundles};
   prepareDesktopProfile(upgrade);
   const next=JSON.parse(fs.readFileSync(file));
   assert.deepEqual(next.dsh.profile.bundles,pkg.dsh.profile.bundles.filter(x=>x!==legacy));
   assert.deepEqual(next.dependencies,pkg.dependencies);
   assert.deepEqual(next.maimiOptionalDefaults,['employee-owned','voice']);
   const saved=fs.readFileSync(file);prepareDesktopProfile(upgrade);
   assert.deepEqual(fs.readFileSync(file),saved);
 } finally {fs.rmSync(f.root,{recursive:true,force:true});}
});

test('RC.2 migrates only a seeded Computer Use bundle and preserves explicit personal installs',()=>{
  for(const explicit of [false,true]){
    const f=fixture();
    const old='@deepseek-ai/dsh-cua-bundle';
    try {
      const args={...f,bundles:['base','web'],patch:[]};
      prepareDesktopProfile({...args,optionalBundles:[old]});
      const manifest=path.join(f.profileRoot,'package.json');
      const file=path.join(f.profileRoot,'cordis.patch.yml');
      fs.writeFileSync(file,'- id: agent-default-model\n  config:\n    model: my-model\n');
      const original=fs.readFileSync(file);
      if(explicit){
        const pkg=JSON.parse(fs.readFileSync(manifest));
        pkg.dependencies[old]='file:custom-bundle';
        fs.writeFileSync(manifest,JSON.stringify(pkg));
      }
      const upgrade={...args,optionalBundles:[],retiredOptionalBundles:[old]};
      prepareDesktopProfile(upgrade);
      prepareDesktopProfile(upgrade);
      const pkg=JSON.parse(fs.readFileSync(manifest));
      assert.equal(pkg.dsh.profile.bundles.includes(old),explicit);
      assert.equal(pkg.dependencies[old],explicit?'file:custom-bundle':undefined);
      assert.deepEqual(fs.readFileSync(file),original);
    } finally {fs.rmSync(f.root,{recursive:true,force:true});}
  }
});

const runtime = process.env.MAIMI_TEST_DSH_ROOT;
test('Windows Computer Use defaults to on and preserves explicit personal settings', {skip:!runtime}, async()=>{
  const moduleUrl = name => pathToFileURL(path.join(runtime,'node_modules/@deepseek-ai',name,'lib/index.js'));
  const {Config} = await import(moduleUrl('dsh-cua'));
  const {composeEntries} = await import(moduleUrl('dsh-app-boot'));
  const initial = [{insert:[{id:'ui-cua',name:'@deepseek-ai/dsh-cua'}]}];
  for (const config of [undefined, {}, {blockPreview:true}, {enabled:false}, {enabled:true}, {enabled:true,blockPreview:true}, {blockSystemInput:false}, {enabled:false,blockSystemInput:true}]) {
    const personal = config ? [{id:'ui-cua',config}] : [];
    const [row] = composeEntries([initial,personal]);
    const settings = Config(row.config ?? {});
    assert.equal(settings.enabled.get(),config?.enabled ?? true);
    assert.equal(settings.blockPreview.get(),config?.blockPreview ?? false);
    assert.equal(settings.blockSystemInput.get(),config?.blockSystemInput ?? true);
    assert.equal(settings.blockAnimations.get(),false);
  }
});
