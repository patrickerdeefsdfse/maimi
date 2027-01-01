// Build a disposable startup index from an already verified DSH Windows payload.
// No user profile, downloaded plugin or generated environment file is read.
import {readFileSync,writeFileSync,lstatSync,realpathSync} from 'node:fs';
import {createHash} from 'node:crypto';
import path from 'node:path';
import {gzipSync} from 'node:zlib';
import assert from 'node:assert/strict';

const [directory,output] = process.argv.slice(2);
assert.ok(directory && output, 'Pass the packaged app/dsh directory and an empty output directory');
const root = realpathSync(directory);
const release = JSON.parse(readFileSync(path.join(root,'desktop-runtime.json'),'utf8'));
assert.equal(release.release.version,'0.4.0-rc.2');
assert.equal(release.release.nodeVersion,'24.22.3');
assert.equal(release.platform,'win32');
assert.equal(release.arch,'x64');
const trusted = new Map(release.files.map(x=>[x.path,x]));
const names = JSON.parse(readFileSync(new URL('./startup-sources.json',import.meta.url),'utf8'));
const digest = bytes=>createHash('sha256').update(bytes).digest('hex');
const head=[],sources=[];
assert.equal(names.length,new Set(names.map(n=>n.toLowerCase())).size);
for (const name of names) {
  assert.match(name,/^(?:@?[\w-][\w.-]*\/)+[\w-][\w.-]*\.[mc]?js$/);
  const key = 'node_modules/' + name;
  const pin = trusted.get(key);
  const file = path.join(root,key);
  assert.ok(pin && pin.bytes <= 2 * 1024 * 1024 && lstatSync(file).isFile(),name);
  assert.equal(realpathSync.native(file),file);
  const bytes = readFileSync(file);
  assert.equal(pin.bytes,bytes.length);
  assert.equal(pin.sha256,digest(bytes),name);
  assert.ok(bytes.equals(Buffer.from(bytes.toString('utf8'))),name);
  head.push([name,bytes.length]);
  sources.push(bytes);
}
// Hash the ordered uncompressed bytes so builds on different zlib versions
// have the same integrity contract. No source maps, credentials or paths to
// installed workspaces enter the archive.
const plain = Buffer.concat([Buffer.from(JSON.stringify(head)+'\n'),...sources]);
assert.equal(digest(plain),'241579e1912dedbf7e64c5005afd286e7c545245355e85ff97302069059cf240');
const gzip = gzipSync(plain,{level:4});
assert.ok(gzip.length < 7 * 1024 * 1024);
writeFileSync(path.join(output,'host-assets.bin'),gzip,{flag:'wx'});
console.log(JSON.stringify({modules:head.length,bytes:gzip.length,sha256:digest(gzip),expanded:plain.length,expandedSha256:digest(plain)}));
