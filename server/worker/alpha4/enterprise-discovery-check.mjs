// Runs against the installed 0.3.0-rc.4 runtime and the code in the assembled worker.
import assert from 'node:assert/strict';
import http from 'node:http';
import path from 'node:path';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { randomBytes } from 'node:crypto';
const root = process.env.MAIMI_NATIVE_ROOT || '/opt';
const dsh = path.join(root, 'dsh');
const requireDSH = createRequire(path.join(dsh, 'package.json'));
const load = name => import(pathToFileURL(requireDSH.resolve('@deepseek-ai/' + name)));
const local = relative => import(pathToFileURL(path.join(root, relative)));
const {Context} = await load('cordis');
const {SkillRegistry, isUserInvocable} = await load('dsh-skill');
const {createEnterpriseSkillProvider} = await local('dsh/toolkit/enterprise-task-skills.mjs');
const {registerGuardedProvider} = await local('personal-cloud/distributed-skills.mjs');
const ewKeys = [
  'material-selection','material-alternatives','datasheet-assistant','bom-draft','bom-optimization',
  'enterprise-knowledge','knowledge-authoring','ew-case-search','component-compare','technical-research',
];
const names = [...ewKeys,'infrastructure-monitor','meeting-documents','sales-order-approval','sales-orders'];
let policy = [...names,'company-ppt-template'];
let requests = 0;
const token = randomBytes(32).toString('hex');
const api = http.createServer((req,res) => {
  req.resume();
  if (req.url !== '/bundled' || req.headers.authorization !== 'Bearer ' + token || req.method !== 'POST') {
    res.writeHead(403).end();
    return;
  }
  requests++;
  res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify({skills:policy}));
});
await new Promise(resolve => api.listen(0,'127.0.0.1',resolve));
const endpoint = 'http://127.0.0.1:' + api.address().port;
const ctx = new Context();
try {
  for (const plugin of [SkillRegistry,(await load('dsh-session-data-persisted')).default,(await load('dsh-session-projection')).default,(await load('dsh-system-prompt')).default,(await load('dsh-tools')).default,await load('dsh-tool-registry-native')]) {
    await ctx.plugin(plugin).await();
  }
  registerGuardedProvider(ctx.skills, control => createEnterpriseSkillProvider(ctx, control), {endpoint,token});
  let pptChecked = false;
  if (process.env.MAIMI_FIXTURE_WITHOUT_PPT !== '1') {
    const ppt = await local('dsh/company-ppt-template/index.mjs');
    ppt.apply({skills:{registerProvider: provider => registerGuardedProvider(ctx.skills,provider,{endpoint,token})}});
    pptChecked = true;
  }
  const slashNames = async () => (await ctx.skills.list()).filter(isUserInvocable).map(s => s.name).sort();
  assert.deepEqual(await slashNames(), [...names,...(pptChecked?['company-ppt-template']:[])].sort());
  for (const name of names) {
    const skill = await ctx.skills.get(name);
    assert.equal(skill.source,'bundled');
    assert.match(skill.content,/mcp__maimi__load_tools/);
  }
  if (pptChecked) assert.ok((await ctx.skills.get('company-ppt-template')).content.length);
  policy = ['enterprise-knowledge'];
  assert.deepEqual(await slashNames(), policy);
  assert.equal(await ctx.skills.get('knowledge-authoring'),undefined);
  policy = ['sales-orders'];
  assert.deepEqual(await slashNames(), ['sales-orders']);
  for (const revoked of ['sales-order-approval',...ewKeys]) assert.equal(await ctx.skills.get(revoked),undefined);
  const adapter = await local('dsh/toolkit/adapter/index.mjs');
  await ctx.plugin({name:'accept-enterprise-tools',inject:['tools'],apply(scope){adapter.apply(scope,{endpoint:endpoint+'/__megmeet/tool-execute',token});}}).await();
  const toolNames = agent => ctx.tools.getAll(agent).map(tool => tool.name).sort();
  const loader = 'mcp__maimi__load_tools', a={}, b={};
  assert.deepEqual(toolNames(a), [loader]);
  assert.deepEqual(toolNames(b), [loader]);
  const select = (agent,tools) => ctx.tools.get(loader,agent).execute({tools},{agent});
  await assert.rejects(select(a,['enterprise_project_call','unknown']));
  assert.deepEqual(toolNames(a),[loader]);
  assert.match(await select(a,['enterprise_tool_catalog']), /Loaded:/);
  assert.match(await select(a,['enterprise_tool_catalog']), /Already loaded:/);
  assert.deepEqual(toolNames(a),['enterprise_tool_catalog',loader]);
  assert.deepEqual(toolNames(b),[loader]);
  await ctx.emit('agent/disposed',{agent:a});
  assert.deepEqual(toolNames(a),[loader]);
  console.log(JSON.stringify({ok:true,nativeSlash:names,revocation:true,companyPpt:pptChecked,mcpInitially:[loader],agentIsolation:true,scopeCleanup:true,policyChecks:requests}));
} finally {
  await ctx.fiber.dispose();
  api.closeAllConnections();
  await new Promise(resolve => api.close(resolve));
}
