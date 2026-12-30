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
      if(typeof query!=='string'||!query.trim()||query.length>400||/[\u0000-\u001f]/u.test(query)) {
        throw Error('请使用单行搜索关键词，长度为 1 到 400 个字符，去掉换行或制表符后重试。');
      }
      let response,data;
      try {
        response=await fetch(url,{method:'POST',redirect:'error',signal,
          headers:{authorization:'Bearer '+process.env.MAIMI_LOCAL_MODEL_TOKEN,'content-type':'application/json'},
          body:JSON.stringify({query})});
        if (response.ok) data=await response.json();
        else void response.body?.cancel().catch(()=>{});
      } catch {
        signal?.throwIfAborted();
        throw Error('搜索未完成，请检查网络后重试。');
      }
      if (!response.ok) {
        if (response.status===401) throw Error('公司登录状态已变化，请重新登录后再搜索。');
        if (response.status===403) throw Error('当前账号无法使用联网搜索，请联系公司 IT。');
        if (response.status===429) throw Error('搜索过于频繁，请稍后重试。');
        throw Error('联网搜索暂时不可用，请稍后重试。');
      }
      const {status,result}=data ?? {};
      if(status!=='completed'||!Array.isArray(result?.sources)) throw Error('搜索结果暂时无法读取，请稍后重试。');
      return {sources:result.sources,truncated:result.truncated===true};
    },
  });
}
