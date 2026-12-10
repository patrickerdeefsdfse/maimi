import assert from 'node:assert/strict';
import {test} from 'node:test';
import {companyModelDescription, nativeModelDescription} from '../shell/maimi/company-model-description.mjs';
import {sidebarRouteAllowed} from '../runtime/plugins/managed/runtime/policy.mjs';

test('a custom company model keeps its capabilities across the desktop boundary', () => {
  const row = {id:'second', name:'Second', contextWindow:96000, maxTokens:8192, inputModalities:['text','image'],
    reasoning:true, thinkingFormat:'deepseek', apiKey:'test-only', baseURL:'https://test.invalid'};
  const publicModel = companyModelDescription(row);
  assert.equal(publicModel.apiKey, undefined);
  assert.equal(publicModel.baseURL, undefined);
  assert.deepEqual(nativeModelDescription(publicModel), {id:'second', name:'Second', contextWindow:96000,
    maxTokens:8192, input:['text','image'], reasoning:true, compat:{thinkingFormat:'deepseek'}});
  assert.deepEqual(nativeModelDescription({id:'old'}), {id:'old', name:'old'});
});

test('the desktop sidebar can start a side chat while unsafe previews remain blocked', () => {
  const path='/sidebar/api/sidechat.start';
  assert.equal(sidebarRouteAllowed(path,{surface:'desktop'}),true);
  assert.equal(sidebarRouteAllowed(path,{surface:'web'}),false);
  assert.equal(sidebarRouteAllowed('/sidebar/html?unsafe=1',{surface:'desktop'}),false);
});
