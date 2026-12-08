import {isDeepStrictEqual} from 'node:util';

// DSH supplies schema defaults in its effective configuration. Check all authored fields
// and the complete ordered model list. A changed, revoked or ambiguous catalog takes
// the normal write path while the worker is still private.
function includesConfigured(actual,expected) {
  if(expected===null || typeof expected!=='object') return actual===expected;
  if(actual===null || typeof actual!=='object') return false;
  if(Array.isArray(expected)) {
    return Array.isArray(actual) && actual.length===expected.length &&
      expected.every((value,i)=>includesConfigured(actual[i],value));
  }
  return !Array.isArray(actual) && Object.keys(expected).every(key=>
    Object.hasOwn(actual,key) && includesConfigured(actual[key],expected[key]));
}

export function managedCatalogAlreadyActive(view,providerConfig,defaultConfig) {
  if(view?.writable!==true || !Array.isArray(view.namespaces)) return false;
  const providerName=defaultConfig.provider;
  const models=providerConfig.providers?.[providerName]?.models;
  if(!Array.isArray(models) || !models.length) return false;
  const section=ns=>{
    const matches=view.namespaces.filter(e=>e?.ns===ns);
    return matches.length===1 ? matches[0] : undefined;
  };
  const model=section('agent-default-model'),provider=section('llm-pi-ai');
  if(!isDeepStrictEqual(model?.user,defaultConfig) || !isDeepStrictEqual(model?.value,defaultConfig) ||
     !isDeepStrictEqual(provider?.user,providerConfig)) return false;
  if(!Array.isArray(provider.secrets) || provider.secrets.some(x=>x?.set!==false)) return false;
  if(!isDeepStrictEqual(Object.keys(provider.value?.providers??{}),[providerName])) return false;
  return includesConfigured(provider.value,providerConfig);
}
