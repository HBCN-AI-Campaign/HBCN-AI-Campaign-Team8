import test from 'node:test';
import assert from 'node:assert/strict';
import {NerClient} from '../packages/server/src/infrastructure/integrations/inference.js';
import {ServiceError} from '../packages/server/src/infrastructure/integrations/http.js';

const originalFetch=globalThis.fetch;
const response=()=>new Response(JSON.stringify({entities:{person:[{text:'Alice',confidence:0.9,start:0,end:5}],account:[]},offset_unit:'unicode_code_point',coverage:{requested:['person','account'],supported:['person'],unsupported:['account']}}),{status:200,headers:{'content-type':'application/json'}});

test.afterEach(()=>{globalThis.fetch=originalFetch;});

test('NER client rejects incomplete coverage by default',async()=>{
  globalThis.fetch=async()=>response();
  const client=new NerClient({baseUrl:'http://127.0.0.1:18543',token:'fixture-token',allowHttp:true,timeoutMs:1000});
  await assert.rejects(()=>client.entities('Alice 123456',['person','account'],{includeSpans:true}), (error:unknown)=>error instanceof ServiceError&&error.code==='ner_coverage_incomplete');
});

test('NER client can explicitly inspect partial coverage without dropping metadata',async()=>{
  globalThis.fetch=async()=>response();
  const client=new NerClient({baseUrl:'http://127.0.0.1:18543',token:'fixture-token',allowHttp:true,timeoutMs:1000});
  const result=await client.entities('Alice 123456',['person','account'],{includeSpans:true,allowPartialCoverage:true});
  assert.deepEqual(result.coverage?.unsupported,['account']);
  assert.equal(result.entities.person[0]?.text,'Alice');
  assert.equal(result.entities.person[0]?.start,0);
});
