const fs = require('node:fs');
const path = require('node:path');
const {createRequire} = require('node:module');
const load = createRequire(process.env.MAIMI_BUILD_TOOLS_PACKAGE??path.join(__dirname,'package.json'));
const ResEdit = load('resedit');
const PE = load('pe-library');
const stage = path.resolve(process.env.MAIMI_WORK,'windows/win-unpacked');
const file = path.join(stage,'Maimi.exe');
const original = path.resolve(process.env.MAIMI_WORK,'prepared/windows/electron/electron.exe');
const exe = PE.NtExecutable.from(fs.readFileSync(original),{ignoreCert:true});
const res = PE.NtExecutableResource.from(exe);
const tray = fs.readFileSync(path.join(stage,'resources/tray.ico'));
const icon = ResEdit.Data.IconFile.from(tray);
// Reuse the exact PNG renditions already shipped in the Windows icon.
// Keep the high-resolution artwork in the source tree for future builds.
for (const [size,relative] of [[96,'app/renderer/maimi-icon.png'],[256,'icon.png']]) {
  for (let i=0; i<tray.readUInt16LE(4); i++) {
    const entry=6+i*16;
    if ((tray[entry]||256)!==size || (tray[entry+1]||256)!==size) continue;
    const length=tray.readUInt32LE(entry+8), start=tray.readUInt32LE(entry+12);
    const png=tray.subarray(start,start+length);
    if (png.length!==length || png.length<24 || png.readUInt32BE(0)!==0x89504e47 ||
        png.readUInt32BE(16)!==size || png.readUInt32BE(20)!==size) continue;
    const target=path.join(stage,'resources',relative);
    const stat=fs.lstatSync(target);
    if (!stat.isFile() || stat.nlink!==1) throw Error('Unexpected icon destination');
    if (length<stat.size) fs.writeFileSync(target,png);
    break;
  }
}
for (const group of [...res.entries].filter(entry=>entry.type===14)) {
  ResEdit.Resource.IconGroupEntry.replaceIconsForResource(res.entries,group.id,group.lang,icon.icons.map(item=>item.data));
}
const version=JSON.parse(fs.readFileSync(path.join(stage,'resources/app/package.json'))).version.split('.').map(Number);
if(version.length!==3||!version.every(Number.isInteger))throw Error('Invalid product version');
for (const vi of ResEdit.Resource.VersionInfo.fromEntries(res.entries)) {
  vi.setFileVersion(...version,0,1033);
  vi.setProductVersion(...version,0,1033);
  vi.setStringValues({lang:1033,codepage:1200},{ProductName:'麦米办公助手', FileDescription:'麦格米特 MEGMEET · 麦米办公助手',
    OriginalFilename:'Maimi.exe',InternalName:'Maimi',CompanyName:'Megmeet'});
  vi.outputToResourceEntries(res.entries);
}
res.outputResource(exe);
fs.writeFileSync(file,Buffer.from(exe.generate()));
console.log('MAIMI_PRODUCT_ICON_AND_VERSION_READY');
