import test from 'node:test';
import assert from 'node:assert/strict';
import {z} from 'zod';
import {parseDocumentResponseContent} from '../packages/server/src/modules/documents/cloud-extraction-model.ts';
const schema=z.object({value:z.string()}).strict();
const response=(text:string)=>[{type:'message',content:[{type:'output_text',text}]}];
test('response failures record only fixed stage codes',()=>{
 for(const [input,expected] of [[[{type:'tool'}],'azure_stream_protocol'],[response(''),'azure_stream_protocol'],[response('{'),'azure_output_not_json'],[response('{\"value\":1}'),'azure_output_schema']] as const){
  assert.throws(()=>parseDocumentResponseContent(input,schema),(e:any)=>e.code==='invalid_output'&&e.diagnostic===expected);
 }
 assert.deepEqual(parseDocumentResponseContent(response('{\"value\":\"ok\"}'),schema),{refused:false,structured:{value:'ok'}});
});
