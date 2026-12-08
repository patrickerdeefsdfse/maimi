import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {surfaceOf} from './policy.mjs';
export function managedPluginProfile({surface,runtimeRoot='/opt/dsh',pluginRoot=path.join(runtimeRoot,'plugins/managed/runtime'),workspaceRoot='/workspace',authorizedExtraGeneration=false,browserConfig={}}={}) {
 surfaceOf({surface});
 const entry=(id,file,config)=>({id,name:pathToFileURL(path.join(pluginRoot,file)).href,config});
 const plugins=[entry('maimi-managed-plugins','index.mjs',{surface})];
 if(surface==='desktop'){
   plugins.push(entry('maimi-context','context/index.mjs',{surface,workspaceRoot}),
               entry('maimi-documents','files/index.mjs',{surface}));
 }
 plugins.push(entry('maimi-genui','genui/index.mjs',{surface}),entry('maimi-appearance','appearance/index.mjs',{surface}));
 if(surface==='desktop'){
   plugins.push(entry('maimi-browser','browser/index.mjs',{...browserConfig,surface}),
               entry('maimi-better-sidebar','sidebar/index.mjs',{surface,authorizedExtraGeneration}));
 }
 return [{insert:plugins}];
}
