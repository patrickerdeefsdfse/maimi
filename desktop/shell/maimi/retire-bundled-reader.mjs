import {createHash} from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

// Old releases materialized exactly three resources outside the skill registry.
// No globbing: only the two original, content-addressed product builds qualify.
const releases = [
  '5c3b2225c5a0abbda2303213e2f1c41513ca57a23954dd4e9763d149123b698e',
  'c6368346c4159078d907db954b2a7978c6d2bfca87719819c86571c220cf6962',
];
const resources = ['SKILL.md','read-wps.mjs','read-wps.ps1'];

function plainDirectory(directory) {
  const {root}=path.parse(directory);
  let current=root;
  for (const piece of directory.slice(root.length).split(path.sep)) {
    current=path.join(current,piece);
    const stat=fs.lstatSync(current);
    if (stat.isSymbolicLink() || !stat.isDirectory()) return false;
  }
  return true;
}

function originalFiles(directory, digest) {
  if (!plainDirectory(directory)) return;
  const entries=fs.readdirSync(directory);
  if (entries.length!==resources.length || resources.some(name=>!entries.includes(name))) return;
  const hash=createHash('sha256');
  const files=[];
  for (const name of resources) {
    const filename=path.join(directory,name);
    const stat=fs.lstatSync(filename);
    if (!stat.isFile() || stat.isSymbolicLink() || stat.nlink!==1 || stat.size>16384) return;
    hash.update(name+'\0').update(fs.readFileSync(filename));
    files.push({filename,stat});
  }
  if (hash.digest('hex')===digest) return files;
}

// Called only on the authenticated account root after the desktop state marker
// has been verified. A locked, unknown, linked or changed cache remains inert.
// Personal skills, user workspaces and other accounts are never inspected.
export function retireBundledReader(home) {
  if (!path.isAbsolute(home) || !/^[0-9a-f]{32}$/.test(path.basename(home)) ||
      path.basename(path.dirname(home))!=='accounts') return;
  const root=path.join(home,'dsh-runtimes','maimi-wps-read');
  try {
    if (!fs.existsSync(root) || !plainDirectory(root)) return;
  } catch { return; }
  let retired=false;
  for (const digest of releases) {
    const directory=path.join(root,'r102-'+digest.slice(0,20));
    try {
      const files=originalFiles(directory,digest);
      if (!files) continue;
      for (const {filename,stat} of files) {
        const current=fs.lstatSync(filename);
        if (!current.isFile() || current.nlink!==1 || current.ino!==stat.ino ||
            current.size!==stat.size || current.ctimeMs!==stat.ctimeMs) return;
        fs.unlinkSync(filename);
      }
      fs.rmdirSync(directory);
      retired=true;
    } catch { /* Missing or locked resources do not block sign-in. */ }
  }
  if (retired) {
    try { fs.rmdirSync(root); } catch { /* Never recursively remove anything. */ }
  }
}
