import assert from 'node:assert/strict';
import { test } from 'node:test';
import { registerHooks } from 'node:module';
import { resolve } from 'node:path';
import { AsyncLocalStorage } from 'node:async_hooks';
import { createNativeModelScopes } from '../worker/personal-cloud/native-model-scope.mjs';
import { bindNativeTaskContext } from '../worker/personal-cloud/native-task-context.mjs';

test('shared preview converter binds every render to its current live agent', async () => {
  const context = new URL('../worker/personal-cloud/native-task-context.mjs', import.meta.url);
  const converter = new URL('../worker/dsh/office-adapter/preview-converter.mjs', import.meta.url);
  const transport = 'export const PROTOCOL="test"; export const runEngine=(...args)=>globalThis.__previewEngine(...args);';
  const hooks = registerHooks({ resolve(specifier, parent, next) {
    if (parent.parentURL === converter.href) {
      if (specifier === './transport.mjs') return {url:'data:text/javascript,' + encodeURIComponent(transport), shortCircuit:true};
      if (specifier === '/opt/personal-cloud/native-task-context.mjs') return {url:context.href, shortCircuit:true};
    }
    return next(specifier, parent);
  }});
  const initiator = new AsyncLocalStorage();
  const people = new Map();
  const agents = {get:id=>people.get(id), currentInitiator:()=>initiator.getStore()};
  const scopes = createNativeModelScopes({agents, subagents:{rootOf:agent=>agent}});
  const receipts = [];
  globalThis.__previewEngine = async (_config, request) => {
    scopes.validateToolScope(request.nativeScope);
    assert.equal(request.officeSessionId, request.nativeScope.rootSessionId);
    receipts.push(request.nativeScope);
    return {missingFonts:[]};
  };
  try {
    bindNativeTaskContext(scopes, () => assert.fail('mock conversion does not request credentials'));
    const preview = await (await import(converter)).createConverter();
    const input = {inputPath:resolve('document.docx'), outputPath:resolve('document.pdf')};
    for (const [index, suffix] of ['000000000001','000000000002'].entries()) {
      const id = '00000000-0000-0000-0000-' + suffix;
      const agent = {id,session:{id}};
      people.set(id, agent);
      scopes.claim(id, index + 1);
      await scopes.runPrompt(id, index + 1, {sessionId:id}, () =>
        initiator.run(agent, () => preview.render(input)));
      assert.deepEqual(receipts.at(-1), {rootSessionId:id, sessionId:id, generation:index + 1});
    }
    await assert.rejects(preview.render(input), /REVOKED|CROSS_SESSION/);
    assert.equal(receipts.length, 2);
    await preview.dispose();
  } finally {
    hooks.deregister();
    delete globalThis.__previewEngine;
  }
});
