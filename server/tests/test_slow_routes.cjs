'use strict';
const assert = require('node:assert/strict');
const { slowRoutes } = require('../gateway/app/observability/cluster-assets/app.js');
for (const data of [null, {}, {routes:[]}]) {
  assert.deepEqual(slowRoutes(data), {title:'暂无慢请求分类样本',lines:[]});
}
const view = slowRoutes({public_count:9,public_slow:2,internal_count:1,internal_slow:1,
  routes:[{route:'workspace_open',requests:9,slow:2,peak_ms:6200.13},
    {route:'worker_search',requests:1,slow:1,peak_ms:5000},{route:'unknown-private-name'}]});
assert.match(view.title, /对外 2\/9 .* 内部 1\/1/);
assert.equal(view.lines.length, 2);
assert.match(view.lines[0], /工作区打开与排队.*2\/9/);
assert.match(view.lines[1], /内部搜索.*1\/1/);
assert.ok(!JSON.stringify(view).includes('private-name'));
const labels = {
  portal:'官网首页', download:'客户端下载与更新', admin:'后台入口',
  model_catalog:'模型目录', plugins:'插件与权限', connectors:'企业连接器', other:'其他请求',
};
const additions = slowRoutes({
  public_count:14, public_slow:7, internal_count:0, internal_slow:0,
  routes:Object.keys(labels).map(route=>({route,requests:2,slow:1,peak_ms:5000})),
});
assert.equal(additions.lines.length, Object.keys(labels).length);
Object.values(labels).forEach((name, i)=>assert.ok(additions.lines[i].startsWith(name+'　1/2')));
console.log('PASS slow route labels, scope separation, pre-upgrade empty sample, unknown values');
