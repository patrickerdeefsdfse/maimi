import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {surfaceOf} from './policy.mjs';

export function managedPluginProfile({
  surface, runtimeRoot='/opt/dsh', pluginRoot=path.join(runtimeRoot,'plugins/managed/runtime'),
  workspaceRoot='/workspace', authorizedExtraGeneration=false, browserConfig={},
}={}) {
  surfaceOf({surface});
  const entry=(id,file,config)=>({id,name:pathToFileURL(path.join(pluginRoot,file)).href,config});
  const extensions=[entry('maimi-managed-plugins','index.mjs',{surface}),
    entry('maimi-genui','genui/index.mjs',{surface})];
  if(surface==='desktop')extensions.push(
    entry('maimi-browser','browser/index.mjs',{...browserConfig,surface}),
    entry('maimi-better-sidebar','sidebar/index.mjs',{surface,authorizedExtraGeneration}),
    entry('maimi-desktop-pilot','desktop-pilot/index.mjs',{surface,runtimeRoot,grantMode:'skill_grant'}));
  return [{insert:extensions}];
}
