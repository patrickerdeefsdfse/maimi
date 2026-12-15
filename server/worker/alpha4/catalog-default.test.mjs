import assert from 'node:assert/strict';
import test from 'node:test';
import {
  COMPANY_CHAT_MODEL, MANAGED_PROVIDER, createCatalogUpdater, defaultChatModel, normalizeCatalog, providerPatch
} from '../personal-cloud/catalog.mjs';

const legacy = {id:COMPANY_CHAT_MODEL};
for (const model of [
  {id:'deepseek-v4.1-flash-1214'},
  {id:'deepseek-v4.1-flash-261214'},
  {id:'deepseek-v4.1-flash-20261214'},
  {id:'deepseek-flash'},
  {id:'opaque',name:'DeepSeek V4.1 Flash 1214'},
  legacy
]) {
  test('honors a valid gateway default without rewriting the model ID ' + model.id, async () => {
    const data = model === legacy ? [legacy] : [legacy,model];
    const catalog = normalizeCatalog({data,default_model:model.id});
    assert.equal(defaultChatModel(catalog),model.id);
    const {models} = providerPatch(catalog,'http://localhost').providers[MANAGED_PROVIDER];
    assert.deepEqual(models.map(entry=>entry.id),data.map(entry=>entry.id));
    assert.equal(models.at(-1).compat.thinkingFormat,'deepseek');
    const calls=[];
    const apply = createCatalogUpdater(async (method,params) => calls.push([method,params]),'http://localhost');
    await apply(catalog);
    assert.equal(calls[1][1].patch.model,model.id);
    await apply(catalog,{preserveDefault:true});
    assert.deepEqual(calls.map(c=>c[0]),['settings/replace','settings/update','settings/replace']);
  });
}

test('missing authorization and partial name matches never select a new model',()=>{
  assert.throws(()=>normalizeCatalog({data:[legacy],default_model:'deepseek-v4.1-flash-1214'}),/default model invalid/);
  for (const id of ['deepseek-v4.1-flash-1214-preview','other-deepseek-flash','unknown']) {
    const catalog=normalizeCatalog({data:[{id}],default_model:id});
    assert.equal(defaultChatModel(catalog),'megmeet-unavailable');
    assert.equal(providerPatch(catalog,'http://localhost').providers[MANAGED_PROVIDER].models[0].compat,undefined);
    assert.equal(defaultChatModel(normalizeCatalog({data:[legacy,{id}],default_model:id})),legacy.id);
  }
  assert.deepEqual(providerPatch(normalizeCatalog({data:[],default_model:null}),'http://localhost'),{providers:{}});
});
