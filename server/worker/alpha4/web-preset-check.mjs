// Offline smoke test for the Web-only legacy preset alias in the finished image.
import assert from 'node:assert/strict';
import path from 'node:path';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';

const installed=createRequire(path.join(process.argv[2] ?? '/opt/dsh','package.json'));
const load=name=>import(pathToFileURL(installed.resolve(name)).href);
const {Context}=await load('@deepseek-ai/cordis');
const {default:Registry,agentPresetProjectionDefinition:projection}=
  await load('@deepseek-ai/dsh-agent-preset-registry');
let choice='ptc';
const registry=new Registry(new Context(),{default:'cordis',selectedDefault:{get:()=>choice}});
assert.equal(registry.defaultId,'standard');
choice='minimal';
assert.equal(registry.defaultId,'minimal');
assert.equal(projection.init({agentPreset:'ptc'}),'standard');
assert.equal(projection.init({agentPreset:'cordis'}),'cordis');
assert.equal(projection.apply('minimal',{type:'agent-preset/selected',data:{agentPreset:'ptc'}}),'standard');
assert.equal(projection.apply('standard',{type:'agent-preset/selected',data:{agentPreset:'minimal'}}),'minimal');
assert.equal(projection.stateVersion,2);
assert.equal(typeof await registry.register({id:'ptc',plugins:[]}),'function');
await assert.rejects(registry.resolve('ptc'),/Unknown agent preset/);
