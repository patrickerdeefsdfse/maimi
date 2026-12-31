import assert from 'node:assert/strict';
import {copyFile, link, mkdir, mkdtemp, readFile, readdir, rm, symlink, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {retireBundledReader} from '../shell/maimi/retire-bundled-reader.mjs';

const parts=['SKILL.md','read-wps.mjs','read-wps.ps1'];
const prefix='r102-c6368346c4159078d907';
const cache=home=>join(home,'dsh-runtimes','maimi-wps-read');
async function setup(t) {
  const root=await mkdtemp(join(tmpdir(),'retire-maimi-'));
  t.after(()=>rm(root,{recursive:true,force:true}));
  const home=join(root,'accounts','a'.repeat(32));
  await mkdir(home,{recursive:true});
  return {root,home};
}

test('a similarly named or modified skill remains untouched, including personal skills', async t=>{
  const {home}=await setup(t);
  const paths=[join(home,'skills','wps-read'),join(home,'workspace','.agents','skills','wps-read'),
    join(cache(home),prefix),join(cache(home),'r102-'+'f'.repeat(20))];
  for (const dir of paths) {
    await mkdir(dir,{recursive:true});
    for (const file of parts) await writeFile(join(dir,file),'personal');
  }
  retireBundledReader(home);
  for (const dir of paths) for (const file of parts) assert.equal(await readFile(join(dir,file),'utf8'),'personal');
});

const prior=process.env.MAIMI_TEST_PRIOR_APP;
test('retire only pristine prior release assets in the active account, never links or edited content',
  {skip:!prior}, async t=>{
    const {root,home}=await setup(t);
    const original=join(prior,'maimi','wps-read');
    const folder=join(cache(home),prefix);
    const linked=join(root,'unrelated');
    const populate=async dir=>{
      await mkdir(dir,{recursive:true});
      for (const file of parts) await copyFile(join(original,file),join(dir,file));
    };
    await populate(linked);
    await mkdir(cache(home),{recursive:true});
    await symlink(linked,folder,process.platform==='win32'?'junction':'dir');
    retireBundledReader(home);
    assert.deepEqual(await readdir(folder),await readdir(linked));
    await rm(folder);
    await populate(folder);
    await writeFile(join(folder,'notes.txt'),'keep');
    retireBundledReader(home);
    assert.equal((await readdir(folder)).length,4);
    await rm(join(folder,'notes.txt'));
    await writeFile(join(folder,parts[0]),'personal');
    retireBundledReader(home);
    assert.equal(await readFile(join(folder,parts[0]),'utf8'),'personal');
    await populate(folder);
    const hardlink=join(root,'extra-link');
    await link(join(folder,parts[0]),hardlink);
    retireBundledReader(home);
    assert.equal((await readdir(folder)).length,3);
    await rm(hardlink);
    retireBundledReader(home);
    assert.deepEqual(await readdir(join(home,'dsh-runtimes')),[]);
    assert.equal((await readdir(linked)).length,3);
    retireBundledReader(home);
  });
