import assert from 'node:assert/strict';
import test from 'node:test';
import {Readable} from 'node:stream';
import {forwardEw} from '../shell/maimi/ew-bridge.mjs';
import {ewPageLink} from '../shell/maimi/ew-links.mjs';

const origin='https://company.example.invalid', id='8b1c96cb-edde-4976-90fa-367370b19adf';
const settings=origin+'/v1/connectors/ew/credentials';
const reviews=origin+'/v1/connectors/ew/reviews', review=origin+'/v1/connectors/ew/review/'+id;
const draft={status:'needs_confirmation',draft_id:id,review_url:review,review_list_url:reviews};
const owner={owner:'fixture',token:'fixture',generation:1,expiresAt:Date.now()+3_600_000};

async function bridge(value, listing=false) {
  const req=Readable.from(listing?[]:[Buffer.from(JSON.stringify({connector:'enterprise-knowledge',
    action:'prepare_basic_document',arguments:{code:'kb_demo',doc_title:'Example',content:'x'.repeat(32_000)}}))]);
  req.method=listing?'GET':'POST';req.url=listing?'/v1/ew/catalog':'/v1/ew/invoke';
  const res={writeHead(status){this.status=status;},end(body){this.body=JSON.parse(body);}};
  await forwardEw({req,res,owner,getAuthorization:()=>owner,gatewayOrigin:origin,
    signal:new AbortController().signal,fetchImpl:async()=>Response.json(value)});
  return res;
}

test('both draft receipt envelopes survive desktop transport and lead to the employee review page',async()=>{
  for(const value of [draft,{status:'completed',result:draft}]){
    const result=await bridge(value);
    assert.equal(result.status,200);assert.deepEqual(result.body,draft);
  }
  assert.equal((await bridge({...draft,review_url:reviews})).status,502);
  assert.equal((await bridge({...draft,review_list_url:'https://other.invalid/v1/connectors/ew/reviews'})).status,502);
  const result=await bridge({items:[{plugin_key:'enterprise-knowledge',settings_url:settings,tools:[{name:'list_write_targets',
    input_schema:{type:'object',properties:{}}},{name:'prepare_basic_document',input_schema:{type:'object'}}]}]},true);
  assert.equal(result.body.items[0].settings_url,settings);
  assert.deepEqual(result.body.items[0].tools.map(x=>x.name),['list_write_targets','prepare_basic_document']);
});

test('EW links allow exact company credential and review paths with no alternate origin or parameters',()=>{
  for(const good of [review,reviews,settings]) assert.equal(ewPageLink(good,origin),good);
  for(const invalid of [review+'?to=https://other.invalid',review+'#redirect',review.replace(id,'bogus'),
    review.replace('company.example.invalid','company.example.invalid.other.invalid'),review.replace('https:','http:'),
    review.replace('https://','https://user@'),review.replace('https://','https://p:x@'),
    origin+'/v1/connectors/ew/review/../reviews',origin+'/v1/connectors/ew/%72eviews','file:///windows/system.ini'])
    assert.equal(ewPageLink(invalid,origin),null);
});
