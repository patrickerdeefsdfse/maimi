export const name='maimi-company-search';
export const inject=['web'];

export function apply(ctx,{endpoint}) {
  const url=new URL(endpoint);
  if(url.protocol!=='http:'||url.hostname!=='127.0.0.1'||!url.port||url.pathname!=='/v1/web-search'||url.search||url.hash||url.username||url.password) throw Error('COMPANY_SEARCH_BRIDGE_REQUIRED');
  ctx.web.registerSearchProvider({
    id:'maimi-company',
    description:{zh:'通过当前员工的麦米账号搜索公开网页',en:'Search public pages using your company account'},
    available:()=>Boolean(process.env.MAIMI_LOCAL_MODEL_TOKEN),
    ready:()=>Boolean(process.env.MAIMI_LOCAL_MODEL_TOKEN),
    async search({query},signal) {
      const response=await fetch(url,{method:'POST',redirect:'error',signal,
        headers:{authorization:'Bearer '+process.env.MAIMI_LOCAL_MODEL_TOKEN,'content-type':'application/json'},
        body:JSON.stringify({query})});
      if(!response.ok) throw Error('Company search failed (HTTP '+response.status+')');
      const {status,result}=await response.json();
      if(status!=='completed'||!Array.isArray(result?.sources)) throw Error('Company search returned an invalid result');
      return {sources:result.sources,truncated:result.truncated===true};
    },
  });
}
