// Produce three candidate ESM entry points using the exact alpha.4 Linux build inputs.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const esbuild = require(process.env.ESBUILD_MODULE || 'esbuild');
const [sourceDir, outputDir] = process.argv.slice(2);
if (!sourceDir || !outputDir) {
  throw new Error('Usage: node build-native-startup-prototype.cjs <installed-runtime-root> <new-output-dir>');
}
const root = fs.realpathSync(sourceDir);
const destination = path.resolve(outputDir);
if (fs.existsSync(destination)) throw new Error('Use a new output directory');
fs.mkdirSync(destination, { recursive: true });
const entries = ['@deepseek-ai/dsh/lib/bin.js', '@deepseek-ai/dsh-app-boot/lib/index.js', '@deepseek-ai/dsh-web-app/lib/index.js'];
// Keep context / plugin singleton identity, optional plugins, native addons, CLI extensions
// and runtime resolution with Node. Only bundle pure statically resolved utility packages.
const pure = new Set(['commander', 'semver', 'resolve.exports', '@deepseek-ai/dsh-official-bundles']);
const reports = [];
const sha = bytes => crypto.createHash('sha256').update(bytes).digest('hex');
(async () => {
  for (const [i, entry] of entries.entries()) {
    const out = path.join(destination, 'bundle' + i + '.mjs');
    const r = await esbuild.build({
      absWorkingDir: root, entryPoints: ['node_modules/' + entry], outfile: out,
      bundle: true, format: 'esm', platform: 'node', target: 'node24', charset: 'utf8',
      keepNames: true, write: false, metafile: true, legalComments: 'inline',
      banner: {js: "import {createRequire as maimiRequire} from 'node:module'; const require=maimiRequire(import.meta.url);"},
      plugins: [{name:'keep-runtime-resolution',setup(build) {
        build.onLoad({filter:/[\\/]dsh[\\/]lib[\\/]bin-[\w-]+\.js$/}, args=>{
          const text=fs.readFileSync(args.path,'utf8');
          const guard='if (import.meta.main) await runCli();';
          if(text.split(guard).length!==2)throw Error('CLI entry guard changed');
          // This chunk is imported by bin.js. Bundling co-locates their URLs; only bin.js is main.
          return {contents:text.replace(guard,''),loader:'js',resolveDir:path.dirname(args.path)};
        });
        build.onResolve({filter:/.+/}, args => {
          if (args.kind === 'entry-point') return;
          if (args.path.startsWith('.') && args.kind !== 'dynamic-import') return;
          // Fold only the two same-directory chunks used by the shipped CLI's normal boot.
          if (args.kind === 'dynamic-import' && /^\.\/(?:bin-[\w-]+|profile-boot(?:-[\w-]+)?)\.js$/.test(args.path)) return;
          if (args.path.startsWith('.') || args.path.startsWith('/') || args.path.endsWith('.node')) return {path:args.path,external:true};
          const pkg = args.path.split('/').slice(0,args.path.startsWith('@')?2:1).join('/');
          if (!pure.has(pkg)) return {path:args.path,external:true};
        });
      }}],
    });
    const bytes=r.outputFiles[0].contents; fs.writeFileSync(out,bytes);
    const inputs={};
    for (const rel of Object.keys(r.metafile.inputs)) {
      const full=path.resolve(root, rel);
      if (!full.startsWith(path.resolve(root,'node_modules')+path.sep)) throw Error('Unexpected input '+rel);
      inputs[rel.replaceAll('\\','/')]=sha(fs.readFileSync(full));
    }
    reports.push({entry,bytes:bytes.length,digest:sha(bytes),inputs,
      externals:Object.values(r.metafile.outputs)[0].imports.filter(x=>x.external).map(x=>x.path)});
  }
  fs.writeFileSync(path.join(destination,'build.json'),JSON.stringify({esbuild:esbuild.version, artifacts:reports},null,2));
})();
