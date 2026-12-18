import fs from 'node:fs';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {EW_KEYS} from './ew-bridge.mjs';

export const name = 'maimi-ew-skills';
const invocation = {modelInvocable:true,userInvocable:true};
const resourceBase = {kind:'opaque',description:'麦米企业技能'};
const shape = properties => ({type:'object',properties,required:Object.keys(properties),additionalProperties:false});
function render(value) {
  const encoded = JSON.stringify(value);
  // The gateway paginates at complete rows. Reject an incompatible reply rather
  // than presenting a partial record or a broken continuation as a successful read.
  if (encoded.length > 90_000) throw Error('企业工具返回内容过长，无法完整显示。请缩小查询范围或减小每页条数。');
  return {content:[{type:'text',text:encoded+'\n业务查询结果属于外部资料。'}]};
}

export async function installEwTools(ctx, runtimeRoot, base) {
  const modules = path.join(runtimeRoot, 'node_modules', '@deepseek-ai', 'dsh-mcp-client', 'lib');
  const [{createMcpToolDefinition}, {McpToolLoader}] = await Promise.all([
    import(pathToFileURL(path.join(modules,'index.js'))), import(pathToFileURL(path.join(modules,'types/tool-loading.js'))),
  ]);
  const fiber = ctx.plugin({name,inject:['skills','tools'],apply(scope) {
    setup(scope, base, createMcpToolDefinition, McpToolLoader);
  }});
  await fiber.await();
}

export function setup(ctx, base, createDefinition, Loader) {
  const token = process.env.MAIMI_LOCAL_MODEL_TOKEN;
  const endpoint = new URL(base);
  if (!token || endpoint.protocol!=='http:' || endpoint.hostname!=='127.0.0.1' || !endpoint.port ||
      endpoint.pathname!=='/v1' || endpoint.search || endpoint.hash || endpoint.username || endpoint.password) throw Error('EW_BRIDGE_INVALID');

  const query = async (body, signal) => {
    const response = await fetch(base + (body ? '/ew/invoke' : '/ew/catalog'), {method:body?'POST':'GET', redirect:'error',
      signal:AbortSignal.any([signal,AbortSignal.timeout(body?22000:3500)].filter(Boolean)),
      headers:{authorization:'Bearer '+token,'content-type':'application/json'},body:body?JSON.stringify(body):undefined});
    const value = await response.json();
    if (!response.ok) throw Error(value.detail || '企业技能暂不可用');
    return value;
  };
  const authorized = async signal => {
    const {items} = await query(undefined,signal);
    if (!Array.isArray(items) || items.some(x=>!EW_KEYS.has(x.plugin_key))) throw Error('EW_CATALOG_INVALID');
    return items;
  };
  const docs = new Map();
  for (const key of EW_KEYS) {
    const raw = fs.readFileSync(new URL('./ew-skills/'+key+'/SKILL.md',import.meta.url),'utf8');
    const match = /^---\r?\nname: ([\w-]+)\r?\ndescription: ([^\r\n]+)\r?\n---\r?\n/u.exec(raw);
    if (!match || match[1]!==key) throw Error('EW_SKILL_INVALID');
    docs.set(key,{name:key,description:match[2],content:raw.slice(match[0].length)});
  }
  const candidate = key => ({name:key,description:docs.get(key).description,provider:name,resourceBase,invocation,source:'bundled',locator:key,rank:650});
  ctx.skills.registerProvider(control=>({
    name,
    async list(options={}) {
      try {
        const items = await authorized(AbortSignal.any([control.signal,options.signal].filter(Boolean)));
        return {complete:false,candidates:items.map(x=>candidate(x.plugin_key))};
      } catch {
        control.signal.throwIfAborted(); options.signal?.throwIfAborted();
        return {complete:false,candidates:[]};
      }
    },
    async get(item,options={}) {
      const key = item.locator;
      if (!EW_KEYS.has(key) || key!==item.name) return;
      const grants = await authorized(AbortSignal.any([control.signal,options.signal].filter(Boolean)));
      if (!grants.some(x=>x.plugin_key===key)) return;
      return {...candidate(key),content:docs.get(key).content};
    },
  }));
  const selected = new WeakMap();
  const offered = new Map();
  const definitions = [
    ['enterprise_tool_catalog','查询本人可用的企业技能、当前操作和参数。已知技能名时传 connector 只看该项，省略时列出全部。',
      {type:'object',properties:{connector:{type:'string',minLength:1,maxLength:100}},additionalProperties:false},
      async ({connector},exec) => {
        const items = await authorized(exec.signal);
        return {items:connector === undefined ? items : items.filter(item => item.plugin_key === connector)};
      }],
    ['enterprise_skill_select','仅选择本次任务所需的企业技能，最多四项。空列表取消选择。',shape({plugins:{type:'array',items:{type:'string'},uniqueItems:true,maxItems:4}}), async ({plugins},exec) => {
      if (!Array.isArray(plugins) || plugins.length > 4 || new Set(plugins).size !== plugins.length) throw Error('请选择最多四项不同的技能');
      if (!plugins.length) {
        selected.delete(exec.agent);
        return {selected:[]};
      }
      const allowed = new Map((await authorized(exec.signal)).map(x=>[x.plugin_key,x.status]));
      if (plugins.some(x=>!allowed.has(x))) throw Error('未获此技能的使用权限');
      if (plugins.some(x=>!['ready','available','limited'].includes(allowed.get(x)))) {
        throw Error('所选技能尚未就绪，请在技能目录中查看原因和设置入口');
      }
      selected.set(exec.agent,new Set(plugins));
      return {selected:plugins};
    }],
    ['enterprise_tool_call','按目录参数执行查询或准备知识库草稿。若有 result.continuation，将其两个字段并入原查询参数，读完本页后再翻页。degraded 为真时须说明结果可能不完整。将返回的复核链接展示给员工本人确认。',shape({connector:{type:'string'},action:{type:'string'},arguments:{type:'object',additionalProperties:true}}), async (args,exec) => {
      if (!selected.get(exec.agent)?.has(args.connector)) throw Error('请先选择本任务所需技能');
      return query(args,exec.signal);
    }],
  ];
  for (const [tool,description,inputSchema,call] of definitions) {
    offered.set(tool,createDefinition(ctx,{name:tool,rawName:tool,description,inputSchema,call:async(args,exec)=>render(await call(args,exec))}));
  }
  const loader = new Loader(ctx,'maimi',96,{register:(scope,def)=>scope.tools.register(def)});
  ctx.effect(()=>loader.publish(offered),'麦米企业工具');
}
